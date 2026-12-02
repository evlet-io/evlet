# S3 storage and AWS Lambda

Two optional adapters: private attachments in S3-compatible storage (`evlet[s3]`), and an
experimental AWS Lambda HTTP transport.

## Private S3-compatible attachments

`S3Storage(client, bucket=..., prefix=..., tenant=...)` implements the same private
attachment interface as local storage. The core accepts a configured SDK client
and does not import boto3. Install the optional Playground SDK with its tested
hash lock:

```bash
.venv/bin/python -m pip install --require-hashes -r requirements-s3.lock
```

The tenant factory enables this adapter when `EVLET_OBJECT_BUCKET` is set. Other
settings are `EVLET_OBJECT_PREFIX` (default `evlet`), `EVLET_OBJECT_REGION`
(default `us-east-1`), and optional `EVLET_OBJECT_ENDPOINT` (HTTPS only). Use the
SDK's normal credential provider chain. API, worker, and management processes must
use identical storage configuration. The ordinary single-database Playground
continues to use SQLite attachments.

For R2, supply the account's S3 endpoint and region `auto`. No real S3 or R2 account
has been tested. Check the provider's support for conditional
PUT, object metadata, GET, listing, and deletion before configuring an environment.
The local protocol tests use the real boto3 client and signed requests against a
disposable HTTP object server.

Objects live under `<prefix>/<tenant>/objects/<random-key>`. A conditional namespace
marker binds that prefix to one database. Keep the bucket private and credentials
restricted to the intended prefix and operations. Downloads continue through the
authenticated application; there are no public object URLs or presigned links.
Size limits and record permissions are unchanged. Reads check size and SHA-256
metadata; failures return a generic storage-unavailable response.

Upload bytes precede the metadata commit. Failed transactions can leave orphan
objects; deleting an attachment removes metadata first. The existing explicit
`collect-files` command removes only generated unreferenced keys under that bound
prefix while holding the same SQLite writer lock. No lifecycle deletion policy is
installed. Existing SQLite BLOBs remain readable. Existing local filesystem files
require their original adapter; selecting S3 does not migrate them. Changing an
already-bound bucket or prefix is rejected.

Back up metadata, the namespace marker, and referenced objects consistently while
writes and workers are stopped. Do not run collection against a prefix needed by
an older database backup. Do not attach two writable restored database copies to
the same object prefix. Object storage does not store the tenant database or make
SQLite suitable for a transient serverless filesystem.

## AWS Lambda HTTP transport

Status: experimental. The tests use synthetic gateway events only. There is no
end-to-end test against a real Lambda or API Gateway deployment. The live event
stream (SSE) returns 501 on this transport.

`LambdaHTTP(app, domains=('app.example.com',))` wraps an explicitly initialized ASGI
application as an AWS HTTP API payload-v2 or Lambda Function URL handler. It checks
gateway domain and host agreement, constructs an HTTPS ASGI request, preserves
query strings, cookies, and binary bodies, and returns buffered binary responses
and separate Set-Cookie values. Forwarded host/address headers cannot select the
tenant. Allowed gateway domains are explicit; there is no wildcard fallback.

```python
from evlet import LambdaHTTP

# app is initialized by the consumer and uses independently durable state.
handler = LambdaHTTP(app, domains=('app.example.com',))
```

The adapter bounds requests to 1.5 MB and buffered responses to 4 MB. It does not
run lifespan, start workers, stream responses, provision infrastructure, manage
secrets, or migrate data. The SSE route returns 501; the existing event polling
route is the fallback. API Gateway base-path mapping must deliver the paths the
application expects.

This is a transport adapter, not a deployable Lambda version of the SQLite
Playground. Lambda instance-local files do not provide the required persistent
application database. A live serverless consumer needs an independently durable
database adapter ([database adapters](database-adapters.md)) and a separate job
execution arrangement. Broader deployment hardening remains later work. No Lambda deployment is included.

The protocol follows the official [HTTP API payload-v2 contract](https://docs.aws.amazon.com/apigateway/latest/developerguide/http-api-develop-integrations-lambda.html)
and [Function URL format](https://docs.aws.amazon.com/lambda/latest/dg/urls-invocation.html).
Object behavior follows [S3 PutObject](https://docs.aws.amazon.com/AmazonS3/latest/API/API_PutObject.html)
and the published [R2 S3 compatibility list](https://developers.cloudflare.com/r2/api/s3/api/).

## Verification

Run the existing backend/frontend tests and builds. Install `requirements-s3.lock`
first to include the SDK protocol tests; they otherwise skip when boto3 is absent.
`python scripts/smoke_tenants.py` now also starts a worker and checks real queued
execution, event polling, SSE, cookie replay rejection, and persistence. Its
`--frontend` and `--caddy` variants test Vite and local HTTPS. All use disposable
state and stop their own processes. Local validation does not establish public
cloud operation, production capacity, or deployment readiness.

A known database failure before a task handler starts, or a graceful stop after
claiming, returns the job to the queue without consuming an attempt. Handler
failures still use the task retry policy. A crashed worker retains the existing
lease recovery and attempt limit. CLI servers end live event streams before
waiting for graceful shutdown; other ASGI hosts can call `Application.stop()`, or
`TenantApplication.stop()` for every tenant, when beginning their shutdown drain.
Uvicorn drains connections before lifespan shutdown, so call it from the host's
shutdown hook rather than relying on lifespan.

