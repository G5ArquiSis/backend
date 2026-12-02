# Reparaciones de Prowler a nivel de cuenta/region (RNF03 de la E3).
#
# Son configuraciones unicas por cuenta y region, no recursos de la aplicacion:
#   - aws_ec2_instance_metadata_defaults  -> ec2_instance_account_imdsv2_enabled
#   - aws_ebs_encryption_by_default       -> ec2_ebs_default_encryption
#   - aws_s3_account_public_access_block  -> s3_account_level_public_access_blocks

# IMDSv2 obligatorio por defecto para toda instancia nueva de la region.
# Hop limit 2 para que los contenedores (un salto extra por el bridge de Docker)
# sigan llegando al rol de la instancia.
resource "aws_ec2_instance_metadata_defaults" "cuenta" {
  http_tokens                 = "required"
  http_put_response_hop_limit = 2
  http_endpoint               = "enabled"
  instance_metadata_tags      = "disabled"
}

# Cifrado EBS por defecto. Solo afecta volumenes nuevos; los existentes no se cifran.
resource "aws_ebs_encryption_by_default" "cuenta" {
  enabled = true
}

# Bloqueo de acceso publico S3 a nivel de cuenta. El frontend es privado detras
# de CloudFront con OAC, asi que no se rompe.
resource "aws_s3_account_public_access_block" "cuenta" {
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}
