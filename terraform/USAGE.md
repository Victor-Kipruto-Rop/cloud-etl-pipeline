# Cloud workflow operations

## Local verification

Run `bash scripts/verify_cloud.sh` with Bash and Python 3.11+ from the repository root. The suite clears inherited credentials, limits subprocess lookup to local test utilities and tests the workflow scripts with fakes. It also compiles the application directories from GitLab quality checks. It needs neither Terraform nor AWS access.

Run `python3 scripts/terraform_ci.py modules` separately. This is a blocking inventory check. It requires genuine implementations under `terraform/modules/`. Do not replace missing modules with empty directories, redirect the backend to `infra/aws/data_lake`, or synthesize state. Ensure module addresses, inputs, outputs, provider versions and state lineage match the intended deployment. The inventory check alone cannot establish this. The GitLab data lake job validates a separate module.

Use Python 3.11, Java 17 and PySpark 3.5.5 for `python3 scripts/test_domains.py`. It uses two local threads and synthetic CSV, text and SQLite fixtures. The application suite needs the repository requirements and a dedicated local test PostgreSQL instance. Never use production credentials for tests.

Run `bash scripts/verify_terraform.sh` with Terraform 1.8.5 on Linux amd64. It copies the twelve module definitions and one plan-only test suite to a temporary directory. Provider downloads need registry access or a trusted local filesystem mirror via LOCAL_TF_MIRROR_CONFIG. This checks formatting, initializes with the backend disabled, validates and runs mocked plans without an AWS account. The lock file covers Linux amd64. Validate provider checksums before adding another platform.

## Infrastructure scope

All twelve modules are new implementations. Map the deployed resources to the new addresses before any use. A successful local check cannot establish remote state compatibility. No automatic imports, migrations, scheduled state machines or SageMaker executions are included. Even idle infrastructure can incur substantial charges, especially two NAT gateways, Redshift, MWAA and Kinesis.

Networking uses two AZs with private service subnets. S3 separates data, release and log buckets. IAM scopes six execution roles. Secrets Manager creates an empty Kaggle secret. Set KAGGLE_SECRET_NAME to the ingestion secret ARN and provision its value outside Terraform. Attach separate read permissions to the ingestion identity. Redshift manages its own password. Glue defines jobs, crawlers and the catalog. Step Functions uses a guard Lambda, synchronous Glue runs and crawler polling. It accepts a date string in the date field. Do not run competing orchestrators for the same data. MWAA requires separate DAG publication and private access. Kinesis provisions streams without producers. SageMaker expects an image reading /opt/ml/processing/input and writing /opt/ml/processing/output, with DataDate supplied per execution. Monitoring uses the existing SNS topic. Check regional availability, quotas, runtime versions, network policy, permissions and charges independently.

## Controls and prerequisites

Every cloud switch defaults to off when absent. Only authenticated operators should control repository variables and protected environments. Configure branch protections and reviewer rules first. No environment or credentials are provisioned by this patch.

| Input | Meaning |
|---|---|
| AWS_REGION and AWS_ACCOUNT_ID | Repository variables for a single approved region and twelve-digit account. Different accounts require separate bindings and roles before operation. |
| TF_CLOUD_ENABLED | Opt into manual Terraform plans. Drift and apply also require this switch. |
| TF_DRIFT_ENABLED | Separately opt into the daily and manual dev, staging, prod matrix. |
| TF_APPLY_ENABLED | Separately permit a reviewed, first-attempt manual request. Leave disabled during investigation. |
| TF_STATE_REVIEW_SHA | Repository variable matching the full main SHA after independent review of all resource addresses, state lineage, naming, cost and adoption steps. Leave unset until that review is complete. |
| PROCESSING_IMAGE | Approved ECR processing image in the bound account and region, pinned with @sha256 and 64 lowercase hex digits. Required for cloud Terraform runs. |
| ETL_TARGET | Explicit dev, staging or prod. Jobs and crawlers have a target prefix outside prod. Match both bucket variables to the Terraform outputs for this target. |
| TF_BACKENDS_JSON | Secret containing a JSON object keyed by dev, staging and prod. Each value requires exactly five strings named account, region, bucket, table and topic. The last is the existing SNS topic ARN for this environment. Never commit live values. |
| TF_PLAN_ROLE_ARN | Main-branch OIDC reader with required provider read access, state read/versioning and DynamoDB lock permissions. |
| TF_APPLY_ROLE_ARN | Environment-only secret for a separate, narrowly authorized writer with a 150-minute session limit. Never expose this role to a pull request, the plan job or the default branch subject. |
| DEPLOY_HEALTH_URL | Trusted HTTPS base URL for the production health gate. The check expects a healthy response at /health. |
| ETL_ENABLED and ETL_SCHEDULE_ENABLED | The first permits a confirmed manual ETL run. Both are required for a schedule. |
| GLUE_PUBLISH_ENABLED and ETL_NOTIFY_ENABLED | Separate switches for manual immutable script publication and failure notifications. |
| ETL_DATA_BUCKET and GLUE_SCRIPTS_BUCKET | Two distinct approved S3 bucket names. Verify the region and source layout explicitly. |
| ETL_RUN_ROLE_ARN and GLUE_PUBLISH_ROLE_ARN | Distinct OIDC secrets for running the job and publishing its assets. The run role needs a six-hour session limit. Only the publisher uses the production environment. |

Boolean switches are GitHub variables with the exact string `true`. The AWS identity and bucket owners must match the account binding. The branch subject for readers is `repo:Victor-Kipruto-Rop/cloud-etl-pipeline:ref:refs/heads/main`. Protected job roles must use the exact environment subject ending in `:environment:dev`, `:environment:staging`, or `:environment:production` and the AWS STS audience. Require independent reviewers, prevent self-review and restrict deployment branches to main. Verify these controls in GitHub before enabling any write role. The included IAM example covers state reads only. It is not the complete provider or application policy.

## State and deployment

The backend is partial. Only temporary configuration is rendered. With target dev, the stored key is `cloud-etl-pipeline/dev/terraform.tfstate` and the existing named workspace maps to `env/dev/cloud-etl-pipeline/dev/terraform.tfstate` in S3. Confirm this exact layout for each target against the owner’s inventory. A different path, default workspace, cross-account binding or unversioned bucket requires review. No workspace creation or state migration is performed.

The bootstrap workflow only validates with its backend disabled. Separate bootstrap infrastructure requires an independent state owner and review. The optional bootstrap example now uses bucket-owner-enforced ownership and protects bucket and lock table from destruction. The example OIDC module denies its legacy bootstrap identity and removes state object writes from its reader. Review existing ACLs and IAM consumers before adopting either example. Neither example is applied by these workflows.

Push and PR jobs perform local verification and backend-free validation only. A missing module fails that job. Manual planning uses the target workspace and an isolated Terraform data directory. Refresh-only drift runs separately for each target. Exit 0 is clean, 2 is drift, and any other nonzero is an error. Setup exit 2 becomes a check failure.

An apply request requires a prior plan review for the same commit and target. The operator must supply the digest from that review and a confirmation of the form `APPLY <target> <full-main-SHA>`. Each apply uses its GitHub environment. Prod also depends on the reusable production approval and health check. The job computes a fresh saved plan, compares the canonical JSON, backend, target and SHA with the reviewed digest and uses only that same local plan file. The top-level plan timestamp is excluded. New changes, deletions, replacements, unsupported actions, reruns and mismatches block apply. Time-dependent or role-sensitive plan data may require a fresh review. Raw plan files and JSON are never uploaded. Review console output with appropriate access controls. The code cannot prove reviewer settings or operator independence.

## ETL operations

Manual dispatch supports ecommerce, healthcare, finance, sports, climate or all. Every target passes preflight before the first start. At most two jobs run concurrently. Each run verifies the release, a ready crawler, nonempty required inputs and an empty destination. Each transform writes Parquet under processed/<domain>/<date>/ and refuses to overwrite tables. If a write fails, partial output can remain. Inputs live under raw/<domain>/<date>/. Supply an ISO date and RUN followed by a space and the full main SHA. The optional UTC schedule selects ecommerce only. Reruns are rejected.

| Domain | Input and interpretation |
|---|---|
| Ecommerce | Six Olist files listed in scripts/glue_ci.py. |
| Healthcare | heart.csv with binary target. Identical observations retain a count. The observation hash cannot identify a patient. The partition year comes from the snapshot date. |
| Finance | Nonempty Stocks/*.txt and ETFs/*.txt with daily OHLCV. Keep market suffixes. Exchange is unknown when unavailable. Returns compare successive observations. |
| Sports | database.sqlite with Match, League, Team and Player. Each read-only driver projection is capped at 500,000 rows. Allow enough driver disk for the source. |
| Climate | Four Berkeley Earth CSVs listed in config/domains.yaml. Separate global, country, state and city grains. Omit unmeasured observations. |

Ingestion remains separate. Explicitly set ETL_DATA_BUCKET and AWS_REGION to match this deployment before using ingestion. The YAML defaults refer to the original project. Review source rights, headers, quality thresholds, duplicates and production volumes before use. Synthetic fixtures cannot certify current upstream datasets.

The publishing workflow requires production approval and PUBLISH followed by a space and the full SHA. It creates checksum-verified, content-addressed script objects and a deterministic common.zip. Terraform calculates the same release path from the checkout. Verify publication before any job uses that path. The runner rejects a mismatched release. Grant the publisher only prefix listing, checksums and conditional creation. Use AWS CLI v2 with checksum, conditional put and list-crawls support. A fresh completed crawl does not verify downstream queries.

The Glue run identity needs read access for preflight and job history, plus explicit job and crawler start permissions restricted to these resources. SNS is optional after authentication. Reserve the crawler for this workflow. Starting a crawler returns no unique run handle. The runner correlates the first new crawl by ID and timestamp and rejects ambiguity. Polling deadlines and the workflow timeout do not cancel work already started in AWS. Inspect Glue history, any partial output and the crawler before retrying. Never delete a partition just to pass preflight.
