/*
 * CloudFront web application firewall.
 *
 * Purpose:
 *   Protect CloudFront with managed WAF rules and associate the Free plan.
 *
 * Responsibilities:
 *   - Enforce per-IP rate limits and AWS managed threat protections.
 *   - Associate the edge resources with the CloudFront Free subscription.
 */

resource "aws_wafv2_web_acl" "web" {
  #checkov:skip=CKV2_AWS_31:WAF request logging is not included in the CloudFront Free plan.
  region = "us-east-1"
  name   = local.name
  scope  = "CLOUDFRONT"

  default_action {
    allow {}
  }

  # Block IP addresses exceeding 2,000 requests in five minutes.
  rule {
    name     = "rate-limit"
    priority = 0
    action {
      block {}
    }
    statement {
      rate_based_statement {
        aggregate_key_type    = "IP"
        evaluation_window_sec = 300
        limit                 = 2000
      }
    }
    visibility_config {
      cloudwatch_metrics_enabled = false
      metric_name                = "rate-limit"
      sampled_requests_enabled   = false
    }
  }

  # Apply AWS managed protection against common web attacks.
  rule {
    name     = "common-rules"
    priority = 1
    override_action {
      none {}
    }
    statement {
      managed_rule_group_statement {
        name        = "AWSManagedRulesCommonRuleSet"
        vendor_name = "AWS"
      }
    }
    visibility_config {
      cloudwatch_metrics_enabled = false
      metric_name                = "common-rules"
      sampled_requests_enabled   = false
    }
  }

  # Block known malicious request patterns with AWS managed rules.
  rule {
    name     = "known-bad-inputs"
    priority = 2
    override_action {
      none {}
    }
    statement {
      managed_rule_group_statement {
        name        = "AWSManagedRulesKnownBadInputsRuleSet"
        vendor_name = "AWS"
      }
    }
    visibility_config {
      cloudwatch_metrics_enabled = false
      metric_name                = "known-bad-inputs"
      sampled_requests_enabled   = false
    }
  }

  visibility_config {
    cloudwatch_metrics_enabled = false
    metric_name                = local.name
    sampled_requests_enabled   = false
  }
}

resource "aws_pricingplanmanager_subscription" "web" {
  plan_family   = "CloudFront"
  plan_tier     = "FREE"
  resource_arns = [aws_cloudfront_distribution.web.arn, aws_wafv2_web_acl.web.arn]
}
