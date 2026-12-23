/*
 * Investigation data stores.
 *
 * Purpose:
 *   Host the synthetic investigation corpus in a managed Bedrock Knowledge Base
 *   and an Aurora PostgreSQL database that the Gateway tools read.
 *
 * Responsibilities:
 *   - Provision Aurora Serverless v2 with the Data API in an isolated network.
 *   - Provision the report bucket, S3 Vectors index and Knowledge Base.
 *   - Load the corpus into both stores during apply with a dedicated loader.
 *   - Grant the tool target read-only access and the loader write access.
 */

locals {
  investigation_database = "investigation"
  embedding_model_arn    = "arn:${data.aws_partition.current.partition}:bedrock:${var.region}::foundation-model/amazon.titan-embed-text-v2:0"
}

###############################
# Encryption
###############################

# Encrypt the database, its secrets and Performance Insights apart from other data.
resource "aws_kms_key" "investigation" {
  description         = "${local.name} investigation database and secrets"
  enable_key_rotation = true
  policy              = data.aws_iam_policy_document.chat_memory.json
}

###############################
# Database network:
# Two private subnets satisfy the Aurora subnet group. They have no routes out,
# and the database security group admits nothing, because tools use the Data API.
###############################

# Hold only the database; it has no internet or NAT path.
resource "aws_vpc" "investigation" {
  cidr_block           = "10.43.0.0/24"
  enable_dns_support   = true
  enable_dns_hostnames = true
  tags                 = { Name = "${local.name}-investigation" }
}

# Remove all rules from the default security group so nothing uses it implicitly.
resource "aws_default_security_group" "investigation" {
  vpc_id = aws_vpc.investigation.id
}

# Place the database subnets in two zones as Aurora requires.
resource "aws_subnet" "investigation" {
  for_each                = { a = 0, b = 1 }
  vpc_id                  = aws_vpc.investigation.id
  availability_zone       = "${var.region}${each.key}"
  cidr_block              = cidrsubnet(aws_vpc.investigation.cidr_block, 2, each.value)
  map_public_ip_on_launch = false
  tags                    = { Name = "${local.name}-investigation-${each.key}" }
}

# Admit no network connections; the Data API reaches the cluster without them.
resource "aws_security_group" "investigation" {
  name        = "${local.name}-investigation"
  description = "Investigation database, Data API access only"
  vpc_id      = aws_vpc.investigation.id
}

# Group the isolated subnets for the cluster.
resource "aws_db_subnet_group" "investigation" {
  name       = "${local.name}-investigation"
  subnet_ids = [for subnet in aws_subnet.investigation : subnet.id]
}

# Keep a year of encrypted flow records for the database network.
resource "aws_cloudwatch_log_group" "investigation_flow" {
  name              = "/aws/vpc/${local.name}-investigation"
  retention_in_days = 365
  kms_key_id        = aws_kms_key.logs.arn
}

# Record any connection attempt to the database network.
resource "aws_flow_log" "investigation" {
  vpc_id          = aws_vpc.investigation.id
  traffic_type    = "ALL"
  log_destination = aws_cloudwatch_log_group.investigation_flow.arn
  iam_role_arn    = aws_iam_role.browser_flow.arn
}

###############################
# Aurora Serverless v2 database
###############################

# Scale to zero after an idle hour; the tool target retries while it resumes.
resource "aws_rds_cluster" "investigation" {
  #checkov:skip=CKV2_AWS_27:Statement logging would record the reader password the loader sets.
  #checkov:skip=CKV_AWS_139:Enabled in prod; dev and playground are destroyed with their stack.
  #checkov:skip=CKV2_AWS_8:Synthetic data is reloaded from source on every apply; automated backups suffice.
  cluster_identifier                  = "${local.name}-investigation"
  engine                              = "aurora-postgresql"
  engine_mode                         = "provisioned"
  engine_version                      = "17.7"
  database_name                       = local.investigation_database
  master_username                     = "investigation_admin"
  manage_master_user_password         = true
  master_user_secret_kms_key_id       = aws_kms_key.investigation.arn
  storage_encrypted                   = true
  kms_key_id                          = aws_kms_key.investigation.arn
  enable_http_endpoint                = true
  iam_database_authentication_enabled = true
  db_subnet_group_name                = aws_db_subnet_group.investigation.name
  vpc_security_group_ids              = [aws_security_group.investigation.id]
  backup_retention_period             = 7
  copy_tags_to_snapshot               = true
  deletion_protection                 = var.environment == "prod"
  skip_final_snapshot                 = var.environment != "prod"
  final_snapshot_identifier           = "${local.name}-investigation-final"
  enabled_cloudwatch_logs_exports     = ["postgresql"]
  serverlessv2_scaling_configuration {
    min_capacity             = 0
    max_capacity             = 1
    seconds_until_auto_pause = 3600
  }
}

# Serve the cluster from one serverless instance.
resource "aws_rds_cluster_instance" "investigation" {
  #checkov:skip=CKV_AWS_118:Performance Insights and exported PostgreSQL logs cover this synthetic database.
  identifier                      = "${local.name}-investigation-1"
  cluster_identifier              = aws_rds_cluster.investigation.id
  instance_class                  = "db.serverless"
  engine                          = aws_rds_cluster.investigation.engine
  engine_version                  = aws_rds_cluster.investigation.engine_version
  db_subnet_group_name            = aws_db_subnet_group.investigation.name
  publicly_accessible             = false
  auto_minor_version_upgrade      = true
  performance_insights_enabled    = true
  performance_insights_kms_key_id = aws_kms_key.investigation.arn
}

# Hold the read-only role credential; the loader sets and rotates it on every load.
resource "aws_secretsmanager_secret" "investigation_reader" {
  #checkov:skip=CKV2_AWS_57:The loader replaces the password on every corpus load.
  name_prefix             = "${local.name}-investigation-reader-"
  kms_key_id              = aws_kms_key.investigation.arn
  recovery_window_in_days = 7
}

###############################
# Knowledge Base storage
###############################

# Hold one plain-text report per source ID for Knowledge Base ingestion.
resource "aws_s3_bucket" "reports" {
  bucket_prefix = substr("${local.name}-reports-", 0, 37)
}

resource "aws_s3_bucket_public_access_block" "reports" {
  bucket                  = aws_s3_bucket.reports.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_versioning" "reports" {
  bucket = aws_s3_bucket.reports.id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "reports" {
  bucket = aws_s3_bucket.reports.id
  rule {
    id     = "retire-old-report-versions"
    status = "Enabled"
    filter {}
    abort_incomplete_multipart_upload { days_after_initiation = 7 }
    noncurrent_version_expiration { noncurrent_days = 30 }
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "reports" {
  bucket = aws_s3_bucket.reports.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

# Refuse unencrypted transport to the report bucket.
data "aws_iam_policy_document" "reports_bucket" {
  provider = aws.policy
  statement {
    effect    = "Deny"
    actions   = ["s3:*"]
    resources = [aws_s3_bucket.reports.arn, "${aws_s3_bucket.reports.arn}/*"]
    principals {
      type        = "*"
      identifiers = ["*"]
    }
    condition {
      test     = "Bool"
      variable = "aws:SecureTransport"
      values   = ["false"]
    }
  }
}

resource "aws_s3_bucket_policy" "reports" {
  bucket     = aws_s3_bucket.reports.id
  policy     = data.aws_iam_policy_document.reports_bucket.json
  depends_on = [aws_s3_bucket_public_access_block.reports]
}

# Store report embeddings without a standing vector database cost.
resource "aws_s3vectors_vector_bucket" "reports" {
  vector_bucket_name = "${local.name}-reports"
  encryption_configuration {
    sse_type = "AES256"
  }
}

# Match Titan Text Embeddings v2; Bedrock text and metadata stay non-filterable to fit the filter size limit.
resource "aws_s3vectors_index" "reports" {
  vector_bucket_name = aws_s3vectors_vector_bucket.reports.vector_bucket_name
  index_name         = "reports"
  data_type          = "float32"
  dimension          = 1024
  distance_metric    = "cosine"
  metadata_configuration {
    non_filterable_metadata_keys = ["AMAZON_BEDROCK_TEXT", "AMAZON_BEDROCK_METADATA"]
  }
}

###############################
# Knowledge Base
###############################

# Restrict role assumption to Knowledge Bases in this account.
data "aws_iam_policy_document" "knowledge_base_trust" {
  provider = aws.policy
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["bedrock.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [data.aws_caller_identity.current.account_id]
    }
    condition {
      test     = "ArnLike"
      variable = "aws:SourceArn"
      values   = ["arn:${data.aws_partition.current.partition}:bedrock:${var.region}:${data.aws_caller_identity.current.account_id}:knowledge-base/*"]
    }
  }
}

resource "aws_iam_role" "knowledge_base" {
  name               = "${local.name}-knowledge-base"
  assume_role_policy = data.aws_iam_policy_document.knowledge_base_trust.json
}

# Embed with the one model, read only the report prefix and write only the reports index.
data "aws_iam_policy_document" "knowledge_base" {
  provider = aws.policy
  statement {
    actions   = ["bedrock:InvokeModel"]
    resources = [local.embedding_model_arn]
  }
  statement {
    actions   = ["s3:ListBucket"]
    resources = [aws_s3_bucket.reports.arn]
    condition {
      test     = "StringLike"
      variable = "s3:prefix"
      values   = ["reports/*"]
    }
  }
  statement {
    actions   = ["s3:GetObject"]
    resources = ["${aws_s3_bucket.reports.arn}/reports/*"]
  }
  statement {
    actions   = ["s3vectors:GetIndex", "s3vectors:PutVectors", "s3vectors:GetVectors", "s3vectors:DeleteVectors", "s3vectors:QueryVectors"]
    resources = [aws_s3vectors_index.reports.index_arn]
  }
}

resource "aws_iam_role_policy" "knowledge_base" {
  role   = aws_iam_role.knowledge_base.id
  policy = data.aws_iam_policy_document.knowledge_base.json
}

# Retrieve cited synthetic reports by meaning; Cedar decides who may search.
resource "aws_bedrockagent_knowledge_base" "reports" {
  name     = "${local.name}-reports"
  role_arn = aws_iam_role.knowledge_base.arn
  knowledge_base_configuration {
    type = "VECTOR"
    vector_knowledge_base_configuration {
      embedding_model_arn = local.embedding_model_arn
      embedding_model_configuration {
        bedrock_embedding_model_configuration {
          dimensions          = 1024
          embedding_data_type = "FLOAT32"
        }
      }
    }
  }
  storage_configuration {
    type = "S3_VECTORS"
    s3_vectors_configuration {
      index_arn = aws_s3vectors_index.reports.index_arn
    }
  }
  depends_on = [aws_iam_role_policy.knowledge_base]
}

# Each report is short, so it is embedded whole and cited as one passage.
resource "aws_bedrockagent_data_source" "reports" {
  name                 = "reports"
  knowledge_base_id    = aws_bedrockagent_knowledge_base.reports.id
  data_deletion_policy = "DELETE"
  data_source_configuration {
    type = "S3"
    s3_configuration {
      bucket_arn         = aws_s3_bucket.reports.arn
      inclusion_prefixes = ["reports/"]
    }
  }
  vector_ingestion_configuration {
    chunking_configuration {
      chunking_strategy = "NONE"
    }
  }
}

###############################
# Tool target read access
###############################

# The tool target may search the Knowledge Base and query only as the reader role.
data "aws_iam_policy_document" "investigation_reader" {
  provider = aws.policy
  statement {
    actions   = ["bedrock:Retrieve"]
    resources = [aws_bedrockagent_knowledge_base.reports.arn]
  }
  statement {
    actions   = ["rds-data:ExecuteStatement"]
    resources = [aws_rds_cluster.investigation.arn]
  }
  statement {
    actions   = ["secretsmanager:GetSecretValue"]
    resources = [aws_secretsmanager_secret.investigation_reader.arn]
  }
  statement {
    actions   = ["kms:Decrypt"]
    resources = [aws_kms_key.investigation.arn]
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["secretsmanager.${var.region}.amazonaws.com"]
    }
  }
}

resource "aws_iam_role_policy" "investigation_reader" {
  role   = aws_iam_role.lambda["mock"].id
  policy = data.aws_iam_policy_document.investigation_reader.json
}

###############################
# Corpus loader:
# A separate function and role reuse the signed tool artifact. Only the loader
# holds the database administrator secret, report writes and ingestion.
###############################

resource "aws_iam_role" "investigation_loader" {
  name               = "${local.name}-investigation-loader"
  assume_role_policy = data.aws_iam_policy_document.lambda_trust.json
}

# Keep loader diagnostics encrypted; it logs no corpus content.
resource "aws_cloudwatch_log_group" "investigation_loader" {
  name              = "/aws/lambda/${local.name}-investigation-loader"
  retention_in_days = 365
  kms_key_id        = aws_kms_key.logs.arn
}

# Administer the database, publish the reader password, write reports and run ingestion.
data "aws_iam_policy_document" "investigation_loader" {
  provider = aws.policy
  statement {
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.investigation_loader.arn}:*"]
  }
  # X-Ray ingestion does not support resource-level permissions.
  statement {
    actions   = ["xray:PutTraceSegments", "xray:PutTelemetryRecords"]
    resources = ["*"]
  }
  statement {
    actions   = ["rds-data:ExecuteStatement", "rds-data:BatchExecuteStatement"]
    resources = [aws_rds_cluster.investigation.arn]
  }
  statement {
    actions   = ["secretsmanager:GetSecretValue"]
    resources = [aws_rds_cluster.investigation.master_user_secret[0].secret_arn]
  }
  statement {
    actions   = ["secretsmanager:PutSecretValue"]
    resources = [aws_secretsmanager_secret.investigation_reader.arn]
  }
  statement {
    actions   = ["kms:Decrypt", "kms:GenerateDataKey"]
    resources = [aws_kms_key.investigation.arn]
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["secretsmanager.${var.region}.amazonaws.com"]
    }
  }
  statement {
    actions   = ["s3:PutObject"]
    resources = ["${aws_s3_bucket.reports.arn}/reports/*"]
  }
  statement {
    actions   = ["bedrock:StartIngestionJob", "bedrock:GetIngestionJob"]
    resources = [aws_bedrockagent_knowledge_base.reports.arn]
  }
}

resource "aws_iam_role_policy" "investigation_loader" {
  role   = aws_iam_role.investigation_loader.id
  policy = data.aws_iam_policy_document.investigation_loader.json
}

# Run one load at a time from the signed tool artifact.
resource "aws_lambda_function" "investigation_loader" {
  function_name                  = "${local.name}-investigation-loader"
  role                           = aws_iam_role.investigation_loader.arn
  runtime                        = local.functions.mock.runtime
  handler                        = "loader.lambda_handler"
  timeout                        = 900
  memory_size                    = 256
  architectures                  = ["arm64"]
  reserved_concurrent_executions = 1
  s3_bucket                      = aws_signer_signing_job.lambda["mock"].signed_object[0].s3[0].bucket
  s3_key                         = aws_signer_signing_job.lambda["mock"].signed_object[0].s3[0].key
  source_code_hash               = filebase64sha256("${path.module}/../artifacts/mock.zip")
  code_signing_config_arn        = aws_lambda_code_signing_config.app.arn
  kms_key_arn                    = aws_kms_key.logs.arn
  tracing_config {
    mode = "Active"
  }
  environment {
    variables = {
      DATABASE_CLUSTER_ARN = aws_rds_cluster.investigation.arn
      DATABASE_NAME        = local.investigation_database
      ADMIN_SECRET_ARN     = aws_rds_cluster.investigation.master_user_secret[0].secret_arn
      DATABASE_SECRET_ARN  = aws_secretsmanager_secret.investigation_reader.arn
      REPORTS_BUCKET       = aws_s3_bucket.reports.id
      KNOWLEDGE_BASE_ID    = aws_bedrockagent_knowledge_base.reports.id
      DATA_SOURCE_ID       = aws_bedrockagent_data_source.reports.data_source_id
    }
  }
  depends_on = [aws_iam_role_policy.investigation_loader, aws_cloudwatch_log_group.investigation_loader]
}

# Reload both stores whenever the corpus or loader changes; a failed load fails the apply.
resource "aws_lambda_invocation" "investigation_load" {
  function_name = aws_lambda_function.investigation_loader.function_name
  input         = jsonencode({ corpus = filesha256("${path.module}/../backend/lambdas/mock/src/corpus.py") })
  triggers = {
    corpus = filesha256("${path.module}/../backend/lambdas/mock/src/corpus.py")
    loader = filesha256("${path.module}/../backend/lambdas/mock/src/loader.py")
  }
  depends_on = [aws_rds_cluster_instance.investigation]
}
