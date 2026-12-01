# Prowler (RNF03 · G05)

| Reporte | Fecha | Alcance |
|---|---|---|
| [`inicial/`](inicial/) | 2026-12-01 14:03 (hora local) | Cuenta del grupo, `us-east-2` + servicios globales, antes de cualquier cambio de la E3 |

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

Los 3 hallazgos a reparar (severidad media o superior) se eligen y documentan en la
iteración de reparaciones, con evidencia y el reporte posterior.
