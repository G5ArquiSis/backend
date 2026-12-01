output "backend_public_ip" {
  value = aws_eip.backend.public_ip
}

output "api_dns_target" {
  description = "Destino del CNAME de api_domain."
  value       = aws_apigatewayv2_domain_name.api.domain_name_configuration[0].target_domain_name
}

output "cloudfront_domain" {
  description = "Destino del CNAME de app_domain."
  value       = aws_cloudfront_distribution.frontend.domain_name
}
