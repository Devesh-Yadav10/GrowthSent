# AWS foundation without spending credits

This release adds optional AWS control-plane capabilities and keeps real email
transport local only. It does not provision compute, storage, queues, sending,
mail receiving, DNS, hosting, logs, paid validation, or dedicated IPs. The
default `GROWTHSENT_AWS_FREE_MODE=off` makes zero AWS requests during app
startup or normal operation. Clerk, MongoDB and Atlas Search are unchanged.

## Features

| Feature | Implementation | Pricing boundary |
| --- | --- | --- |
| IAM / STS | Validate the actual AWS caller against exact account and assumed-role name before each AWS operation | No AWS charge for IAM/STS itself |
| SES identity preparation | Only a public, currently owned GrowthSent project domain; operator CLI prepares an absent domain identity; read-only setup check and DKIM CNAME values in Mail settings | SES pricing meters email and paid extras, not identity setup; no email is sent or received, no paid plan is selected |
| IAM Access Analyzer | Basic identity policy validation CLI | Basic validation is free; no paid custom policy checks or internal/unused analyzers |
| AWS Budgets | Operator-only, monitoring-only account-wide gross cost alert plan/status/create, with actual 80% and forecast 100% notifications | Monitoring and email notifications are free; no budget actions, SNS, or paid budget reports |

Budgets are delayed notifications, not a real-time spending cap. Account-wide
means existing unrelated AWS usage is included, by design. Credits and refunds
are excluded from the budget's cost calculation so credit-covered usage still
counts toward the threshold. No budgets are created automatically.

AWS services such as EC2, SES sending/receiving, S3, Lambda, SQS and CloudWatch
can incur charges after allowances are exhausted. They are not activated by this
release. No reliance on startup credits, trial credits, or metered free quotas.

## Activation

1. Install optional AWS SDK: `pip install -r requirements-aws-free.txt`.
2. Provide an approved short-lived IAM assumed-role session using the AWS
   SDK's normal credential chain (an instance role, developer SSO/assumed
   role, or other approved federation). Never store AWS keys in the frontend,
   MongoDB, a project config, or a customer's account. The connector login
   does not automatically supply credentials to the app. Configure:

   ```sh
   export GROWTHSENT_AWS_ACCOUNT_ID="<expected account ID>"
   export GROWTHSENT_AWS_REGION=ap-south-1
   export GROWTHSENT_AWS_ROLE="<exact expected runtime role name>"
   ```

   The caller must be an assumed role in that account with precisely that
   name, not root, an IAM user key or another role. This is a safety check,
   not a substitute for IAM least privilege.

   Separate the runtime read-only identity-check role from the operator
   role allowed to create identities and monitoring budgets. Generate/review
   scoped IAM policies from the actual SDK code; do not blindly grant
   AdministratorAccess, SendEmail, infra create permissions, billing actions,
   DNS write access, or IAM policy mutations to the application. The AWS
   IAM Policy Autopilot command for a checked-out source tree is:

   ```sh
   uvx iam-policy-autopilot@latest generate-policies \
     "$(pwd)/growthsent_workspace/aws_free.py" \
     --region ap-south-1 --account "$GROWTHSENT_AWS_ACCOUNT_ID" \
     --service-hints sts sesv2 budgets accessanalyzer --pretty
   ```

   It's a starting point for operator policy review; split read vs write
   capabilities before applying anything. No role/policy was created or changed.

3. Private operator read-only check:

   ```sh
   python -m growthsent_workspace.aws_free_cli doctor
   ```

   Reports correct-role identity and regional SES sandbox/production and
   quota configuration. It does not enable or test mail delivery.

4. To enable the authenticated dashboard's read-only SES verification helper,
   set `GROWTHSENT_AWS_FREE_MODE=on` and start the existing backend normally.
   The Mail settings card appears only for a verified public project domain.
   Clicking **Check AWS setup** calls the existing owner-authenticated API,
   which checks active ownership before and after the AWS query. Unavailable
   AWS status does not prevent ordinary mail/support browsing. Public
   visitors cannot access it. No account number, quota, policy, credential,
   or customer domain data from a different project is returned. The card
   uses actual SES identity status and the exact API-provided DKIM hosted
   zone, not guessed DNS values. It explicitly shows local-only delivery.

5. Operator-only SES domain identity preparation, after application schema is
   initialized and the founder has proved the domain by adding GrowthSent's
   TXT record:

   ```sh
   python -m growthsent_workspace.aws_free_cli prepare-domain PROJECT_ID your-domain.tld --mongo --confirm
   ```

   Or use `--data /absolute/existing/local-workspace` instead of `--mongo`.
   The command requires the exact project, a current domain lease and fresh
   authoritative DNS proof, rejects local `.test` domains, and creates only
   a missing SES domain identity. It does not change an existing identity or
   send a verification email for a mailbox. It does not publish DKIM/MX
   records or request production access. An operator can then review the
   displayed DKIM CNAMEs and manually arrange DNS in a separate approved step.
   Domain verification is not internet mailbox hosting or email delivery.

6. Optional free, account-wide budget monitoring:
   ```sh
   python -m growthsent_workspace.aws_free_cli budget-plan --amount 1.00 --email operator@your-domain.tld
   python -m growthsent_workspace.aws_free_cli budget-status
   python -m growthsent_workspace.aws_free_cli budget-create --amount 1.00 --email operator@your-domain.tld --confirm-account-wide
   ```
   The first command works offline. The last is an explicit operator action
   (including permission to receive emails at the supplied address). It
   creates only the named monitoring budget, refuses to overwrite an existing
   one, and never stops resources or attaches a policy.

7. Standard IAM policy lint (no custom checks):
   ```sh
   python -m growthsent_workspace.aws_free_cli validate-policy ./reviewed-policy.json
   ```
   Review all returned finding codes/types before granting policy privileges.
   This command never applies the policy.

## Verification

Tests use actual Boto3 1.45.7 service models and offline Botocore Stubber
responses to check exact API calls and parameters. Tests verify root/wrong
role refusal, SES absence and duplicate-safe setup, authoritative proof
requirements, exact DKIM CNAMEs, budget plan safety, standard IAM validation,
authenticated project isolation and the default-disabled web feature. They
do not verify a live AWS session, an actual domain, email delivery or
notification. The AWS connector asked for reauthentication; the independent
AWS MCP also reported authentication required. No live AWS/DNS/Atlas
mutations were performed.

Official pricing/reference sources (checked 2026-12-23):
- https://docs.aws.amazon.com/IAM/latest/UserGuide/introduction.html
- https://aws.amazon.com/iam/access-analyzer/pricing/
- https://aws.amazon.com/aws-cost-management/aws-budgets/pricing/
- https://aws.amazon.com/ses/pricing/
- https://docs.aws.amazon.com/ses/latest/dg/send-email-authentication-dkim-easy-managing.html
- https://docs.aws.amazon.com/ses/latest/APIReference-V2/API_CreateEmailIdentity.html
