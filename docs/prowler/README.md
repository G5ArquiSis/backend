# Prowler (RNF03 · G05)

| Reporte | Fecha | Alcance |
|---|---|---|
| [`inicial/`](inicial/) | 2026-12-01 14:03 (hora local) | Cuenta del grupo, `us-east-2` + servicios globales, antes de cualquier cambio de la E3 |
| [`posterior/`](posterior/) | 2026-12-01 (tras las reparaciones) | Mismo alcance, después de aplicar `bootstrap` y cerrar el puerto 22 |

Comando (Prowler 5.53, perfil con `SecurityAudit` + `ViewOnlyAccess` como mínimo):

    prowler aws -f us-east-2 --output-formats csv html -o <dir> -F <nombre>

Los IDs de access keys que aparecen como etiquetas de usuarios IAM se enmascaran
(`AKIA****************`) antes de commitear el reporte.

## Resumen del reporte inicial

268 controles evaluados.

| Severidad | FAIL |
|---|---|
| critical | 6 |
| high | 20 |
| medium | 59 |
| low | 26 |

## Reparaciones

Se repararon cuatro hallazgos de severidad alta o crítica (el enunciado pide al menos tres de
severidad media o superior). Los tres primeros quedan en Terraform (`infra/bootstrap/cuenta.tf`);
el cuarto se hizo por CLI sobre el SG existente y `infra/recreate` lo deja cerrado por defecto.

| Hallazgo (check_id) | Severidad | Inicial | Posterior | Cambio |
|---|---|---|---|---|
| `ec2_instance_account_imdsv2_enabled` | high | FAIL | PASS | `aws_ec2_instance_metadata_defaults`: IMDSv2 obligatorio por defecto en la cuenta, hop limit 2 (los contenedores llegan al rol de la instancia) |
| `ec2_ebs_default_encryption` | high | FAIL | PASS | `aws_ebs_encryption_by_default`: todo volumen nuevo sale cifrado |
| `s3_account_level_public_access_blocks` | high | FAIL | PASS | `aws_s3_account_public_access_block` con los cuatro flags; el frontend sigue sirviendo porque el bucket es privado detrás de CloudFront con OAC |
| `ec2_securitygroup_allow_ingress_from_internet_to_tcp_port_22` y `ec2_instance_port_ssh_exposed_to_internet` | high / critical | FAIL | PASS | se borró la regla `sgr-02caadc88ad318b56` (22/tcp desde 0.0.0.0/0) de `sg-0a5752bf1afe8657b`; la EC2 se opera por SSM. En `recreate`, `ssh_cidr` es `null` por defecto |

Evidencia tras aplicar (2026-12-01):

    $ aws ec2 get-instance-metadata-defaults --query AccountLevel
    { "HttpTokens": "required", "HttpPutResponseHopLimit": 2, "HttpEndpoint": "enabled", ... }
    $ aws ec2 get-ebs-encryption-by-default
    { "EbsEncryptionByDefault": true }
    $ aws s3control get-public-access-block --account-id <cuenta>
    { "BlockPublicAcls": true, "IgnorePublicAcls": true, "BlockPublicPolicy": true, "RestrictPublicBuckets": true }
    $ aws ec2 describe-security-group-rules --filters Name=group-id,Values=sg-0a5752bf1afe8657b
    ingreso: solo 80 y 443 desde 0.0.0.0/0
    $ aws ssm describe-instance-information   -> PingStatus Online
    $ curl https://melchort.me/health         -> 200

## Resumen del reporte posterior

| Severidad | FAIL inicial | FAIL posterior |
|---|---|---|
| critical | 6 | 5 |
| high | 20 | 17 |
| medium | 59 | 61 |
| low | 26 | 29 |

Los FAIL nuevos son de recursos que creó la propia E3, no regresiones:

- Bucket de estado `energyshark-tfstate-*` (medium/low): sin KMS propio, MFA delete, object lock,
  replicación, logs de acceso ni notificaciones. Tiene versionado, cifrado SSE-S3 y acceso público
  bloqueado; lo demás se acepta para un bucket de estado de un curso.
- `iam_inline_policy_allows_privilege_escalation` sobre `energyshark-ci-terraform` (high): el rol
  del CI puede crear roles y ponerles políticas, pero solo `energyshark-saga-*` y solo si llevan el
  permissions boundary, y tiene un Deny explícito para tocar boundaries. Es el riesgo aceptado del
  diseño (ver `infra/README.md`).
