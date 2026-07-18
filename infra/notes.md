# Infrastructure notes

Production deployment should separate latency-sensitive API traffic from long-running GPU render work.

Recommended components:

- API: containerized FastAPI behind an HTTP load balancer
- Queue: Redis for MVP, RabbitMQ/SQS for stricter delivery guarantees later
- Worker pools: separate CPU workers for PPTX/SVG/FFmpeg and GPU workers for ComfyUI
- Storage: S3 buckets with per-tenant prefixes and short-lived signed URLs
- Database: PostgreSQL with row-level tenant checks in application services
- Observability: structured logs, job spans, queue depth metrics, render cost per project
- Secrets: cloud secret manager; never store provider credentials in source files
