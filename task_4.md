## AWS Setup and S3 Integration
- Created an AWS account (first created a root account, then created an IAM user main_user and logged in as this IAM user)
- Installed and configured AWS CLI - [screenshot](screenshots/screenshot_0.png)
- Created IAM role variants-ecs-task-role for ECS access - [screenshot](screenshots/screenshot_2.png)
- Created an S3 bucket for VCF and annotation file storage - [screenshot](screenshots/screenshot_1.png)
- Set up proper bucket policy for S3 bucket (private, app-only access):
```
{
    "Version": "2012-10-17",
    "Statement": [
        {
            "Sid": "DenyInsecureTransport",
            "Effect": "Deny",
            "Principal": "*",
            "Action": "s3:*",
            "Resource": [
                "arn:aws:s3:::vcf-and-annotations-s3",
                "arn:aws:s3:::vcf-and-annotations-s3/*"
            ],
            "Condition": {
                "Bool": {
                    "aws:SecureTransport": "false"
                }
            }
        },
        {
            "Sid": "DenyAllExceptAppAndAdmin",
            "Effect": "Deny",
            "Principal": "*",
            "Action": "s3:*",
            "Resource": [
                "arn:aws:s3:::vcf-and-annotations-s3",
                "arn:aws:s3:::vcf-and-annotations-s3/*"
            ],
            "Condition": {
                "StringNotLike": {
                    "aws:PrincipalArn": [
                        "arn:aws:iam::805909320834:role/variants-ecs-task-role",
                        "arn:aws:iam::805909320834:role/managed/AccountFullAccessRole",
                        "arn:aws:iam::805909320834:user/main_user"
                    ]
                }
            }
        }
    ]
}
```
- Added an inline policy to IAM role variants-ecs-task-role to enable access to s3 bucket:
```
{
	"Version": "2012-10-17",
	"Statement": [
		{
			"Sid": "ObjectAccess",
			"Effect": "Allow",
			"Action": [
				"s3:GetObject",
				"s3:PutObject",
				"s3:DeleteObject"
			],
			"Resource": "arn:aws:s3:::vcf-and-annotations-s3/*"
		},
		{
			"Sid": "ListBucket",
			"Effect": "Allow",
			"Action": "s3:ListBucket",
			"Resource": "arn:aws:s3:::vcf-and-annotations-s3"
		}
	]
}
```
- Created an RDS PostgreSQL instance variants-db - [screenshot](screenshots/screenshot_3.png)
- Configured security groups: rds-sg to allow access to the database from my IP and future ECS, ecs-sg to allow ALB traffic to API and alb-sg to allow my IP to reach the load balancer (created later)
- To create tables: first installed the dependencies and downloaded the AWS RDS certificate bundle, then ran alembic:
```
RDS_HOST='variants-db.c56gksoeszy3.eu-north-1.rds.amazonaws.com'
RDS_USER='postgres'

printf 'RDS password: '
read -rs rds_password
printf '\n'

encoded_password=$(printf '%s' "$rds_password" | poetry run python -c \
  'import sys; from urllib.parse import quote; print(quote(sys.stdin.read(), safe=""))')

export DATABASE_URL="postgresql+asyncpg://${RDS_USER}:${encoded_password}@${RDS_HOST}:5432/variants_db?ssl=verify-full"
unset rds_password encoded_password

poetry run alembic upgrade head
poetry run alembic current

#to check the tables
psql "host=$RDS_HOST port=5432 dbname=postgres user=$RDS_USER sslmode=verify-full" -W
```
tables - [screenshot](screenshots/screenshot_4.png)
- Stored the DATABASE_URL in Secrets Manager

## Dockerization and Deployment
- Added RDS certificate (COPY --chown=appuser:appuser certs/rds-global-bundle.pem /app/certs/rds-global-bundle.pem) to Dockerfile
- Built docker image (docker build --platform linux/amd64 --tag variants-api:rds-check .)
- Created ECR repository - [screenshot](screenshots/screenshot_5.png)
- Signed Docker in to ECR, tagged the image, and pushed it - [screenshot](screenshots/screenshot_6.png)
```
REGION=eu-north-1
REPO=genomic-variant-platform

ACCOUNT_ID="$(aws sts get-caller-identity --query Account --output text)"
REGISTRY="${ACCOUNT_ID}.dkr.ecr.${REGION}.amazonaws.com"

aws ecr get-login-password --region "$REGION" |
  docker login --username AWS --password-stdin "$REGISTRY"

TAG="rds-verified-$(date -u +%Y%m%d%H%M%S)"
IMAGE_URI="${REGISTRY}/${REPO}:${TAG}"

docker tag variants-api:rds-check "$IMAGE_URI"
docker push "$IMAGE_URI"
```

## Deploy to AWS ECS Fargate
- Created an ECS cluster - [screenshot](screenshots/screenshot_7.png)
- Created IAM role ecsTaskExecutionRole to be used by the container agent to make AWS API requests - [screenshot](screenshots/screenshot_8.png). Added inline policy so that the container can read the secret for the DATABASE_URL:
```
{
	"Version": "2012-10-17",
	"Statement": [
		{
			"Effect": "Allow",
			"Action": "secretsmanager:GetSecretValue",
			"Resource": "arn:aws:secretsmanager:eu-north-1:805909320834:secret:variants/rds-database-url-Ns4Z3p"
		}
	]
}
```
- Created a Task Definition - [screenshot](screenshots/screenshot_9.png). Added DATABASE_URL, PGSSLROOTCERT, AWS_REGION, S3_BUCKET_NAME	as environment variables in the container
- Created a target group - [screenshot](screenshots/screenshot_10.png)
- Created a Load balancer - [screenshot](screenshots/screenshot_11.png)
- Created an ECS Service with Fargate launch type in ECS cluster - [screenshot](screenshots/screenshot_12.png)
- Verified that the deployed application is accessible via the public URL - [screenshot](screenshots/screenshot_13.png)

## CI/CD Pipeline (CD)
- Added https://token.actions.githubusercontent.com as an OpenID Connect identity provider with audience sts.amazonaws.com
- Created IAM role to give GitHub Actions permission to push to ECR repository, register a task definition revision, and update ECS service. Added an inline policy to this role:
```
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": [
        "ecr:GetAuthorizationToken",
        "ecs:DescribeTaskDefinition",
        "ecs:RegisterTaskDefinition"
      ],
      "Resource": "*"
    },
    {
      "Effect": "Allow",
      "Action": [
        "ecr:BatchCheckLayerAvailability",
        "ecr:BatchGetImage",
        "ecr:InitiateLayerUpload",
        "ecr:UploadLayerPart",
        "ecr:CompleteLayerUpload",
        "ecr:PutImage"
      ],
      "Resource": "arn:aws:ecr:eu-north-1:805909320834:repository/genomic-variant-platform"
    },
    {
      "Effect": "Allow",
      "Action": ["ecs:DescribeServices", "ecs:UpdateService"],
      "Resource": "arn:aws:ecs:eu-north-1:805909320834:service/variants-prod/variants-api"
    },
    {
      "Effect": "Allow",
      "Action": "iam:PassRole",
      "Resource": [
        "arn:aws:iam::805909320834:role/ecsTaskExecutionRole",
        "arn:aws:iam::805909320834:role/variants-ecs-task-role"
      ],
      "Condition": {
        "StringEquals": {
          "iam:PassedToService": "ecs-tasks.amazonaws.com"
        }
      }
    }
  ]
}
```
- In the trust policy of this IAM role added:
```
            "Condition": {
                "StringEquals": {
                    "token.actions.githubusercontent.com:aud": "sts.amazonaws.com",
                    "token.actions.githubusercontent.com:sub": "repo:eshvetsova@37247951/genomic-variant-platform@1457730341:ref:refs/heads/main"
                },
```
- In GitHub, added a new repository variable. Named it AWS_DEPLOY_ROLE_ARN and pasted the ARN of the IAM role as its value.
- Edited the [ci.yml](/.github/workflows/ci.yml) to include the deployment job
- Commited .github/workflows/ci.yml, Dockerfile and certs/rds-global-bundle.pem to task_4, created the PR and merged into main. Confirmed that the job ran successfully - [screenshot](screenshots/screenshot_14.png)
- Confirmed that the service is running
