/*
 * Frontend delivery infrastructure.
 *
 * Purpose:
 *   Serve private frontend assets and API requests through CloudFront.
 *
 * Responsibilities:
 *   - Configure private primary and backup asset buckets.
 *   - Route frontend and API traffic through CloudFront and publish runtime configuration.
 */

###############################
# Private Frontend Storage
###############################

resource "aws_s3_bucket" "web" {
  bucket_prefix = "${local.name}-web-"
}

resource "aws_s3_bucket_public_access_block" "web" {
  bucket                  = aws_s3_bucket.web.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "web" {
  bucket = aws_s3_bucket.web.id
  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_versioning" "web" {
  bucket = aws_s3_bucket.web.id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "web" {
  bucket = aws_s3_bucket.web.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "web" {
  bucket = aws_s3_bucket.web.id
  rule {
    id     = "retire-replaced-assets"
    status = "Enabled"
    filter {}
    abort_incomplete_multipart_upload { days_after_initiation = 7 }
    noncurrent_version_expiration { noncurrent_days = 30 }
  }
}

resource "aws_s3_bucket" "web_failover" {
  bucket_prefix = "${local.name}-web-failover-"
}

resource "aws_s3_bucket_public_access_block" "web_failover" {
  bucket                  = aws_s3_bucket.web_failover.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "web_failover" {
  bucket = aws_s3_bucket.web_failover.id
  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_versioning" "web_failover" {
  bucket = aws_s3_bucket.web_failover.id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "web_failover" {
  bucket = aws_s3_bucket.web_failover.id
  rule {
    id     = "retire-replaced-assets"
    status = "Enabled"
    filter {}
    abort_incomplete_multipart_upload { days_after_initiation = 7 }
    noncurrent_version_expiration { noncurrent_days = 30 }
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "web_failover" {
  bucket = aws_s3_bucket.web_failover.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

###############################
# CloudFront Origin Access
###############################

resource "aws_cloudfront_origin_access_control" "web" {
  name                              = local.name
  origin_access_control_origin_type = "s3"
  signing_behavior                  = "always"
  signing_protocol                  = "sigv4"
}

###############################
# Frontend Navigation and Security Headers
###############################

resource "aws_cloudfront_function" "navigation" {
  name    = "${local.name}-navigation"
  runtime = "cloudfront-js-2.0"
  publish = true
  code    = file("${path.module}/navigation.js")
}

# Retain the old policy until both environments have detached it.
resource "aws_cloudfront_response_headers_policy" "web" {
  name = local.name
  security_headers_config {
    content_security_policy {
      content_security_policy = "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self' https://cognito-idp.${var.region}.amazonaws.com; img-src 'self'; font-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'; object-src 'none'"
      override                = true
    }
    content_type_options { override = true }
    frame_options {
      frame_option = "DENY"
      override     = true
    }
    referrer_policy {
      referrer_policy = "no-referrer"
      override        = true
    }
    strict_transport_security {
      access_control_max_age_sec = 31536000
      preload                    = true
      include_subdomains         = true
      override                   = true
    }
  }
  custom_headers_config {
    items {
      header   = "Permissions-Policy"
      value    = "camera=(), microphone=(), geolocation=()"
      override = true
    }
  }
}

data "aws_cloudfront_response_headers_policy" "web" {
  name = "Managed-SecurityHeadersPolicy"
}

###############################
# Frontend and API Distribution
###############################

resource "aws_cloudfront_distribution" "web" {
  enabled             = true
  is_ipv6_enabled     = true
  default_root_object = "index.html"
  price_class         = "PriceClass_All"
  web_acl_id          = aws_wafv2_web_acl.web.arn
  origin {
    domain_name              = aws_s3_bucket.web.bucket_regional_domain_name
    origin_id                = "web"
    origin_access_control_id = aws_cloudfront_origin_access_control.web.id
  }
  origin {
    domain_name = "${aws_api_gateway_rest_api.api.id}.execute-api.${var.region}.amazonaws.com"
    origin_id   = "api"
    origin_path = "/${var.environment}"
    custom_origin_config {
      http_port              = 80
      https_port             = 443
      origin_protocol_policy = "https-only"
      origin_ssl_protocols   = ["TLSv1.2"]
      origin_read_timeout    = 60
    }
  }
  default_cache_behavior {
    target_origin_id           = "web"
    viewer_protocol_policy     = "redirect-to-https"
    allowed_methods            = ["GET", "HEAD"]
    cached_methods             = ["GET", "HEAD"]
    cache_policy_id            = "4135ea2d-6df8-44a3-9df3-4b5a84be39ad"
    response_headers_policy_id = data.aws_cloudfront_response_headers_policy.web.id
    compress                   = true
    function_association {
      event_type   = "viewer-request"
      function_arn = aws_cloudfront_function.navigation.arn
    }
  }
  ordered_cache_behavior {
    path_pattern               = "/api/*"
    target_origin_id           = "api"
    viewer_protocol_policy     = "https-only"
    allowed_methods            = ["GET", "HEAD", "OPTIONS", "PUT", "POST", "PATCH", "DELETE"]
    cached_methods             = ["GET", "HEAD"]
    cache_policy_id            = "4135ea2d-6df8-44a3-9df3-4b5a84be39ad"
    origin_request_policy_id   = "b689b0a8-53d0-40ab-baf2-68738e2966ac"
    response_headers_policy_id = data.aws_cloudfront_response_headers_policy.web.id
    compress                   = false
  }
  restrictions {
    geo_restriction { restriction_type = "none" }
  }
  viewer_certificate { cloudfront_default_certificate = true }
}

###############################
# Frontend Assets and Runtime Configuration
###############################

locals {
  mime = { html = "text/html", js = "text/javascript", css = "text/css", svg = "image/svg+xml", json = "application/json", woff2 = "font/woff2" }
}

resource "aws_s3_object" "frontend" {
  for_each      = fileset("${path.module}/../artifacts/frontend", "**")
  bucket        = aws_s3_bucket.web.id
  key           = each.value
  source        = "${path.module}/../artifacts/frontend/${each.value}"
  source_hash   = filesha256("${path.module}/../artifacts/frontend/${each.value}")
  content_type  = lookup(local.mime, reverse(split(".", each.value))[0], "application/octet-stream")
  cache_control = "no-cache"
}

resource "aws_s3_object" "config" {
  bucket        = aws_s3_bucket.web.id
  key           = "runtime-config.json"
  content_type  = "application/json"
  cache_control = "no-store"
  content       = jsonencode({ region = var.region, userPoolId = aws_cognito_user_pool.users.id, clientId = aws_cognito_user_pool_client.web.id })
}

resource "aws_s3_object" "frontend_failover" {
  for_each      = fileset("${path.module}/../artifacts/frontend", "**")
  bucket        = aws_s3_bucket.web_failover.id
  key           = each.value
  source        = "${path.module}/../artifacts/frontend/${each.value}"
  source_hash   = filesha256("${path.module}/../artifacts/frontend/${each.value}")
  content_type  = lookup(local.mime, reverse(split(".", each.value))[0], "application/octet-stream")
  cache_control = "no-cache"
}

resource "aws_s3_object" "config_failover" {
  bucket        = aws_s3_bucket.web_failover.id
  key           = "runtime-config.json"
  content_type  = "application/json"
  cache_control = "no-store"
  content       = jsonencode({ region = var.region, userPoolId = aws_cognito_user_pool.users.id, clientId = aws_cognito_user_pool_client.web.id })
}

###############################
# Deployment Outputs
###############################

output "website_url" { value = "https://${aws_cloudfront_distribution.web.domain_name}" }
output "user_pool_id" { value = aws_cognito_user_pool.users.id }
