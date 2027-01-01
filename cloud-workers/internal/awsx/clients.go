package awsx

import (
	"bytes"
	"context"
	"errors"
	"fmt"
	"io"
	"net/url"
	"os"
	"strconv"
	"strings"
	"time"

	"github.com/aws/aws-sdk-go-v2/aws"
	"github.com/aws/aws-sdk-go-v2/config"
	"github.com/aws/aws-sdk-go-v2/credentials"
	"github.com/aws/aws-sdk-go-v2/service/s3"
	"github.com/aws/aws-sdk-go-v2/service/s3/types"
	"github.com/aws/aws-sdk-go-v2/service/sqs"
	sqstypes "github.com/aws/aws-sdk-go-v2/service/sqs/types"
	"github.com/aws/smithy-go"

	"github.com/whatsgooglyKP/ares-loop/cloud-workers/internal/queue"
)

// Settings are local-emulator connection settings. Defaults never point at real AWS.
type Settings struct {
	Region          string
	Endpoint        string
	AccessKey       string
	SecretKey       string
	Bucket          string
	QueueName       string
	DLQName         string
	QueueURL        string
	DLQURL          string
	Visibility      time.Duration
	MaxReceiveCount int
}

func env(key, fallback string) string {
	if v := strings.TrimSpace(os.Getenv(key)); v != "" {
		return v
	}
	return fallback
}

// LoadSettings reads emulator settings from the environment.
func LoadSettings() Settings {
	vis := 10
	if v := env("ARES_VISIBILITY_TIMEOUT", "10"); v != "" {
		if n, err := strconv.Atoi(v); err == nil {
			vis = n
		}
	}
	maxRecv := 3
	if v := env("ARES_MAX_RECEIVE_COUNT", "3"); v != "" {
		if n, err := strconv.Atoi(v); err == nil {
			maxRecv = n
		}
	}
	return Settings{
		Region:          env("AWS_REGION", "us-east-1"),
		Endpoint:        env("AWS_ENDPOINT_URL", "http://127.0.0.1:4566"),
		AccessKey:       env("AWS_ACCESS_KEY_ID", "test"),
		SecretKey:       env("AWS_SECRET_ACCESS_KEY", "test"),
		Bucket:          env("ARES_BUCKET", "ares-jobs"),
		QueueName:       env("ARES_QUEUE", "ares-verify"),
		DLQName:         env("ARES_DLQ", "ares-verify-dlq"),
		Visibility:      time.Duration(vis) * time.Second,
		MaxReceiveCount: maxRecv,
	}
}

// Clients holds SQS and S3 handles bound to the local emulator.
type Clients struct {
	Settings Settings
	SQS      *sqs.Client
	S3       *s3.Client
}

func Connect(ctx context.Context, settings Settings) (*Clients, error) {
	cfg, err := config.LoadDefaultConfig(ctx,
		config.WithRegion(settings.Region),
		config.WithCredentialsProvider(credentials.NewStaticCredentialsProvider(settings.AccessKey, settings.SecretKey, "")),
	)
	if err != nil {
		return nil, err
	}
	sqsClient := sqs.NewFromConfig(cfg, func(o *sqs.Options) {
		o.BaseEndpoint = aws.String(settings.Endpoint)
	})
	s3Client := s3.NewFromConfig(cfg, func(o *s3.Options) {
		o.BaseEndpoint = aws.String(settings.Endpoint)
		o.UsePathStyle = true
	})
	return &Clients{Settings: settings, SQS: sqsClient, S3: s3Client}, nil
}

// EnsureResources creates the bucket, DLQ, and main queue with a redrive policy.
func (c *Clients) EnsureResources(ctx context.Context) error {
	_, err := c.S3.CreateBucket(ctx, &s3.CreateBucketInput{Bucket: aws.String(c.Settings.Bucket)})
	if err != nil && !isBucketExists(err) {
		return fmt.Errorf("create bucket: %w", err)
	}

	dlqURL, err := c.ensureQueue(ctx, c.Settings.DLQName, nil)
	if err != nil {
		return fmt.Errorf("create dlq: %w", err)
	}
	c.Settings.DLQURL = dlqURL

	attrs, err := c.SQS.GetQueueAttributes(ctx, &sqs.GetQueueAttributesInput{
		QueueUrl:       aws.String(dlqURL),
		AttributeNames: []sqstypes.QueueAttributeName{sqstypes.QueueAttributeNameQueueArn},
	})
	if err != nil {
		return fmt.Errorf("dlq arn: %w", err)
	}
	dlqARN := attrs.Attributes[string(sqstypes.QueueAttributeNameQueueArn)]
	redrive := fmt.Sprintf(`{"deadLetterTargetArn":"%s","maxReceiveCount":"%d"}`, dlqARN, c.Settings.MaxReceiveCount)

	queueURL, err := c.ensureQueue(ctx, c.Settings.QueueName, map[string]string{
		"VisibilityTimeout":             strconv.Itoa(int(c.Settings.Visibility.Seconds())),
		"ReceiveMessageWaitTimeSeconds": "5",
		"RedrivePolicy":                 redrive,
	})
	if err != nil {
		return fmt.Errorf("create queue: %w", err)
	}
	c.Settings.QueueURL = queueURL
	return nil
}

func (c *Clients) ensureQueue(ctx context.Context, name string, attributes map[string]string) (string, error) {
	out, err := c.SQS.CreateQueue(ctx, &sqs.CreateQueueInput{
		QueueName:  aws.String(name),
		Attributes: attributes,
	})
	if err != nil && !isQueueExists(err) {
		return "", err
	}
	var queueURL string
	if err == nil {
		queueURL = rewriteQueueURL(aws.ToString(out.QueueUrl), c.Settings.Endpoint)
	} else {
		got, getErr := c.SQS.GetQueueUrl(ctx, &sqs.GetQueueUrlInput{QueueName: aws.String(name)})
		if getErr != nil {
			return "", getErr
		}
		queueURL = rewriteQueueURL(aws.ToString(got.QueueUrl), c.Settings.Endpoint)
	}
	if len(attributes) > 0 {
		_, setErr := c.SQS.SetQueueAttributes(ctx, &sqs.SetQueueAttributesInput{
			QueueUrl:   aws.String(queueURL),
			Attributes: attributes,
		})
		if setErr != nil {
			return "", setErr
		}
	}
	return queueURL, nil
}

func isQueueExists(err error) bool {
	var api smithy.APIError
	if errors.As(err, &api) {
		return api.ErrorCode() == "QueueAlreadyExists" || api.ErrorCode() == "QueueNameExists"
	}
	return strings.Contains(err.Error(), "QueueAlreadyExists")
}

func rewriteQueueURL(queueURL, endpoint string) string {
	if queueURL == "" {
		return queueURL
	}
	// LocalStack often returns sqs.<region>.localhost.localstack.cloud URLs that
	// do not resolve on the host. Keep the path and use the emulator endpoint.
	parsed, err := url.Parse(queueURL)
	if err != nil || parsed.Path == "" {
		return queueURL
	}
	return strings.TrimRight(endpoint, "/") + parsed.Path
}

func isBucketExists(err error) bool {
	var api smithy.APIError
	if errors.As(err, &api) {
		code := api.ErrorCode()
		return code == "BucketAlreadyOwnedByYou" || code == "BucketAlreadyExists"
	}
	return strings.Contains(err.Error(), "BucketAlready")
}

// ResolveQueueURLs fills QueueURL/DLQURL if empty.
func (c *Clients) ResolveQueueURLs(ctx context.Context) error {
	if c.Settings.QueueURL == "" {
		out, err := c.SQS.GetQueueUrl(ctx, &sqs.GetQueueUrlInput{QueueName: aws.String(c.Settings.QueueName)})
		if err != nil {
			return err
		}
		c.Settings.QueueURL = rewriteQueueURL(aws.ToString(out.QueueUrl), c.Settings.Endpoint)
	}
	if c.Settings.DLQURL == "" {
		out, err := c.SQS.GetQueueUrl(ctx, &sqs.GetQueueUrlInput{QueueName: aws.String(c.Settings.DLQName)})
		if err != nil {
			return err
		}
		c.Settings.DLQURL = rewriteQueueURL(aws.ToString(out.QueueUrl), c.Settings.Endpoint)
	}
	return nil
}

// ObjectStore implements store.Store on S3-compatible storage.
type ObjectStore struct {
	Client *s3.Client
	Bucket string
}

func (s *ObjectStore) Put(ctx context.Context, key string, body []byte) error {
	_, err := s.Client.PutObject(ctx, &s3.PutObjectInput{
		Bucket: aws.String(s.Bucket),
		Key:    aws.String(key),
		Body:   bytes.NewReader(body),
	})
	return err
}

func (s *ObjectStore) PutIfAbsent(ctx context.Context, key string, body []byte) (bool, error) {
	_, err := s.Client.PutObject(ctx, &s3.PutObjectInput{
		Bucket:      aws.String(s.Bucket),
		Key:         aws.String(key),
		Body:        bytes.NewReader(body),
		IfNoneMatch: aws.String("*"),
	})
	if err != nil {
		if isPrecondition(err) {
			return false, nil
		}
		// LocalStack versions that reject If-None-Match fall back to check-then-put.
		exists, existsErr := s.Exists(ctx, key)
		if existsErr == nil && exists {
			return false, nil
		}
		if existsErr == nil && !exists {
			if putErr := s.Put(ctx, key, body); putErr != nil {
				return false, putErr
			}
			return true, nil
		}
		return false, err
	}
	return true, nil
}

func isPrecondition(err error) bool {
	var api smithy.APIError
	if errors.As(err, &api) {
		code := api.ErrorCode()
		return code == "PreconditionFailed" || code == "412"
	}
	return strings.Contains(err.Error(), "PreconditionFailed") || strings.Contains(err.Error(), "StatusCode: 412")
}

func (s *ObjectStore) Get(ctx context.Context, key string) ([]byte, error) {
	out, err := s.Client.GetObject(ctx, &s3.GetObjectInput{
		Bucket: aws.String(s.Bucket),
		Key:    aws.String(key),
	})
	if err != nil {
		return nil, err
	}
	defer out.Body.Close()
	return io.ReadAll(out.Body)
}

func (s *ObjectStore) Exists(ctx context.Context, key string) (bool, error) {
	_, err := s.Client.HeadObject(ctx, &s3.HeadObjectInput{
		Bucket: aws.String(s.Bucket),
		Key:    aws.String(key),
	})
	if err != nil {
		var nsk *types.NotFound
		if errors.As(err, &nsk) {
			return false, nil
		}
		var api smithy.APIError
		if errors.As(err, &api) && (api.ErrorCode() == "NotFound" || api.ErrorCode() == "NoSuchKey" || api.ErrorCode() == "404") {
			return false, nil
		}
		if strings.Contains(err.Error(), "NotFound") || strings.Contains(err.Error(), "StatusCode: 404") {
			return false, nil
		}
		return false, err
	}
	return true, nil
}

func (s *ObjectStore) List(ctx context.Context, prefix string) ([]string, error) {
	var keys []string
	var token *string
	for {
		out, err := s.Client.ListObjectsV2(ctx, &s3.ListObjectsV2Input{
			Bucket:            aws.String(s.Bucket),
			Prefix:            aws.String(prefix),
			ContinuationToken: token,
		})
		if err != nil {
			return nil, err
		}
		for _, obj := range out.Contents {
			keys = append(keys, aws.ToString(obj.Key))
		}
		if !aws.ToBool(out.IsTruncated) {
			break
		}
		token = out.NextContinuationToken
	}
	return keys, nil
}

// SQSQueue implements queue.Queue against SQS.
type SQSQueue struct {
	Client          *sqs.Client
	QueueURL        string
	DLQURL          string
	Visibility      time.Duration
	WaitTimeSeconds int32
}

func (q *SQSQueue) Send(ctx context.Context, body string) error {
	_, err := q.Client.SendMessage(ctx, &sqs.SendMessageInput{
		QueueUrl:    aws.String(q.QueueURL),
		MessageBody: aws.String(body),
	})
	return err
}

func (q *SQSQueue) Receive(ctx context.Context, wait time.Duration) (*queue.Message, error) {
	waitSec := q.WaitTimeSeconds
	if waitSec <= 0 {
		waitSec = int32(wait.Seconds())
		if waitSec < 1 {
			waitSec = 1
		}
		if waitSec > 20 {
			waitSec = 20
		}
	}
	vis := int32(q.Visibility.Seconds())
	if vis < 1 {
		vis = 10
	}
	out, err := q.Client.ReceiveMessage(ctx, &sqs.ReceiveMessageInput{
		QueueUrl:                    aws.String(q.QueueURL),
		MaxNumberOfMessages:         1,
		WaitTimeSeconds:             waitSec,
		VisibilityTimeout:           vis,
		MessageSystemAttributeNames: []sqstypes.MessageSystemAttributeName{sqstypes.MessageSystemAttributeNameApproximateReceiveCount},
	})
	if err != nil {
		return nil, err
	}
	if len(out.Messages) == 0 {
		return nil, nil
	}
	msg := out.Messages[0]
	count := 1
	if raw, ok := msg.Attributes[string(sqstypes.MessageSystemAttributeNameApproximateReceiveCount)]; ok {
		if n, err := strconv.Atoi(raw); err == nil {
			count = n
		}
	}
	return &queue.Message{
		ID:           aws.ToString(msg.MessageId),
		Body:         aws.ToString(msg.Body),
		Receipt:      aws.ToString(msg.ReceiptHandle),
		ReceiveCount: count,
	}, nil
}

func (q *SQSQueue) Delete(ctx context.Context, receipt string) error {
	_, err := q.Client.DeleteMessage(ctx, &sqs.DeleteMessageInput{
		QueueUrl:      aws.String(q.QueueURL),
		ReceiptHandle: aws.String(receipt),
	})
	return err
}

func (q *SQSQueue) ChangeVisibility(ctx context.Context, receipt string, timeout time.Duration) error {
	secs := int32(timeout.Seconds())
	if timeout > 0 && secs < 1 {
		secs = 1
	}
	_, err := q.Client.ChangeMessageVisibility(ctx, &sqs.ChangeMessageVisibilityInput{
		QueueUrl:          aws.String(q.QueueURL),
		ReceiptHandle:     aws.String(receipt),
		VisibilityTimeout: secs,
	})
	return err
}

func (q *SQSQueue) SendDLQ(ctx context.Context, body string) error {
	_, err := q.Client.SendMessage(ctx, &sqs.SendMessageInput{
		QueueUrl:    aws.String(q.DLQURL),
		MessageBody: aws.String(body),
	})
	return err
}

func (q *SQSQueue) DLQBodies() []string { return nil }

// Purge clears the main queue. Used by tests and benchmarks.
func (q *SQSQueue) Purge(ctx context.Context) error {
	_, err := q.Client.PurgeQueue(ctx, &sqs.PurgeQueueInput{QueueUrl: aws.String(q.QueueURL)})
	return err
}
