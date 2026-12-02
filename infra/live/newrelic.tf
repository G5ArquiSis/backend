# Alertas de la E3 en New Relic (I5, docs/alertas.md) e integración con AWS.
# La API key (User key) viene de NEW_RELIC_API_KEY; el rol que New Relic asume lo crea bootstrap.

# --- Integración con AWS (métricas de Lambda y Step Functions por polling) ---

resource "newrelic_cloud_aws_link_account" "energyshark" {
  account_id             = var.newrelic_account_id
  name                   = "energyshark"
  metric_collection_mode = "PULL"
  arn                    = "arn:aws:iam::${data.aws_caller_identity.current.account_id}:role/energyshark-newrelic-integration"
}

resource "newrelic_cloud_aws_integrations" "energyshark" {
  account_id        = var.newrelic_account_id
  linked_account_id = newrelic_cloud_aws_link_account.energyshark.id

  lambda {
    aws_regions              = ["us-east-2"]
    metrics_polling_interval = 300
  }

  aws_states {
    aws_regions              = ["us-east-2"]
    metrics_polling_interval = 300
  }
}

# --- Política ---

resource "newrelic_alert_policy" "e3" {
  name                = "EnergyShark E3"
  incident_preference = "PER_CONDITION"
}

# --- Condiciones ---
# Todas son estáticas, con ventanas de 60 s y retraso de 120 s (lo que tarda un evento propio en
# llegar), salvo las de tasa de fallas de la saga (ventana de 20 min). Todas son `critical`:
# los workflows de New Relic solo notifican eso por defecto; la prioridad de la spec va en la
# descripción. En las de pérdida de señal el umbral es inocuo (un conteo nunca es menor que 0):
# lo que importa es `expiration_duration`.
locals {
  app = var.newrelic_app_name

  condiciones = {
    wallet_lenta = {
      name        = "Wallet lenta (master)"
      description = "Prioridad alta. docs/alertas.md § Wallet lenta: p95 de WalletCall.durationMs sobre 5000 ms durante 5 min."
      query       = "SELECT percentile(durationMs, 95) FROM WalletCall WHERE appName = '${local.app}'"
      operator    = "above"
      threshold   = 5000
      window      = 60
      duration    = 300
      occurrences = "all"
      expiration  = null
      open_exp    = null
      close_exp   = null
      fill        = "none"
    }
    consumidor_silencio_city = {
      name        = "Consumidor en silencio: city.TAL"
      description = "Prioridad crítica. docs/alertas.md § Consumidor detenido o atrasado: sin mensajes cycle/wallet por 25 min."
      query       = "SELECT count(*) FROM InboundMessage WHERE appName = '${local.app}' AND feed IN ('cycle', 'wallet')"
      operator    = "below"
      threshold   = 0
      window      = 60
      duration    = 60
      occurrences = "all"
      expiration  = 1500
      open_exp    = true
      close_exp   = false
      fill        = "none"
    }
    consumidor_silencio_market = {
      name        = "Consumidor en silencio: market.TAL"
      description = "Prioridad crítica. docs/alertas.md § Consumidor detenido o atrasado: sin mensajes market por 25 min."
      query       = "SELECT count(*) FROM InboundMessage WHERE appName = '${local.app}' AND feed = 'market'"
      operator    = "below"
      threshold   = 0
      window      = 60
      duration    = 60
      occurrences = "all"
      expiration  = 1500
      open_exp    = true
      close_exp   = false
      fill        = "none"
    }
    consumidor_atrasado = {
      name        = "Consumidor atrasado"
      description = "Prioridad crítica. docs/alertas.md § Consumidor detenido o atrasado: p95 de lagMs sobre 30000 ms durante 5 min."
      query       = "SELECT percentile(lagMs, 95) FROM InboundMessage WHERE appName = '${local.app}'"
      operator    = "above"
      threshold   = 30000
      window      = 60
      duration    = 300
      occurrences = "all"
      expiration  = null
      open_exp    = null
      close_exp   = null
      fill        = "none"
    }
    # Reemplaza a "Connector no late" de la política de la E2 (docs/monitoreo.md). Esa condición
    # vieja se borra a mano de la política "EnergyShark E2" después del apply.
    connector_desconectado = {
      name        = "Connector desconectado"
      description = "Prioridad crítica. docs/alertas.md § Consumidor detenido o atrasado: connector no healthy durante 5 min, o contenedor desaparecido (10 min)."
      query       = "SELECT filter(count(*), WHERE status NOT LIKE '%(healthy)%') FROM ContainerSample WHERE name = 'energyshark-e1-connector-1'"
      operator    = "above"
      threshold   = 0
      window      = 60
      duration    = 300
      occurrences = "all"
      expiration  = 600
      open_exp    = true
      close_exp   = false
      fill        = "none"
    }
    ledger_desviado = {
      name        = "Ledger desviado al cierre"
      description = "Prioridad crítica. docs/alertas.md § Ledger desviado: la conciliación del cierre encontró diferencias contra la wallet."
      query       = "SELECT count(*) FROM LedgerReconciliation WHERE appName = '${local.app}' AND atClose IS TRUE AND deviated IS TRUE"
      operator    = "above"
      threshold   = 0
      window      = 60
      duration    = 300
      occurrences = "at_least_once"
      expiration  = null
      open_exp    = null
      close_exp   = null
      fill        = "none"
    }
    ledger_sin_verificar = {
      name        = "Ledger sin verificar al cierre"
      description = "Prioridad alta. docs/alertas.md § Ledger desviado: la conciliación del cierre falló (outcome = error)."
      query       = "SELECT count(*) FROM LedgerReconciliation WHERE appName = '${local.app}' AND atClose IS TRUE AND outcome = 'error'"
      operator    = "above"
      threshold   = 0
      window      = 60
      duration    = 300
      occurrences = "at_least_once"
      expiration  = null
      open_exp    = null
      close_exp   = null
      fill        = "none"
    }
    saga_atascada = {
      name        = "Saga atascada"
      description = "Prioridad crítica. docs/alertas.md § Saga atascada o fallando: ejecuciones abiertas o reservas retenidas 60 s después de closesAt (AD7)."
      query       = "SELECT max(openAfterClose) + max(retainedReservations) FROM SagaCycleSummary WHERE appName = '${local.app}'"
      operator    = "above"
      threshold   = 0
      window      = 60
      duration    = 300
      occurrences = "at_least_once"
      expiration  = null
      open_exp    = null
      close_exp   = null
      fill        = "none"
    }
    saga_fallando = {
      name        = "Saga fallando"
      description = "Prioridad alta. docs/alertas.md § Saga atascada o fallando: más de 30 % de ejecuciones failed o timedOut en 20 min."
      query       = "SELECT sum(failed + timedOut) / sum(started) * 100 FROM SagaCycleSummary WHERE appName = '${local.app}' AND started >= 3"
      operator    = "above"
      threshold   = 30
      window      = 1200
      duration    = 1200
      occurrences = "all"
      expiration  = null
      open_exp    = null
      close_exp   = null
      fill        = "none"
    }
    # Respaldo con las métricas de Step Functions que llegan por la integración de arriba.
    # Confirmar los nombres con: SELECT uniques(metricName) FROM Metric WHERE metricName LIKE 'aws.states.%'
    saga_fallando_stepfunctions = {
      name        = "Saga fallando (respaldo Step Functions)"
      description = "Prioridad alta. docs/alertas.md § Saga atascada o fallando (respaldo): más de 30 % de ejecuciones fallidas en 20 min según CloudWatch."
      query       = "SELECT (sum(aws.states.ExecutionsFailed) + sum(aws.states.ExecutionsTimedOut)) / sum(aws.states.ExecutionsStarted) * 100 FROM Metric"
      operator    = "above"
      threshold   = 30
      window      = 1200
      duration    = 1200
      occurrences = "all"
      expiration  = null
      open_exp    = null
      close_exp   = null
      fill        = "none"
    }
    outbox_atraso = {
      name        = "Outbox con atraso"
      description = "Prioridad crítica. docs/alertas.md § Outbox con atraso: mensaje pendiente más de 30 s durante 2 min."
      query       = "SELECT max(oldestPendingAgeSeconds) FROM OutboxLag WHERE appName = '${local.app}'"
      operator    = "above"
      threshold   = 30
      window      = 60
      duration    = 120
      occurrences = "all"
      expiration  = null
      open_exp    = null
      close_exp   = null
      fill        = "none"
    }
    outbox_sin_retiros = {
      name        = "Outbox sin retiros"
      description = "Prioridad crítica. docs/alertas.md § Outbox con atraso: sin señal de OutboxLag por 3 min (connector o master detenidos)."
      query       = "SELECT max(oldestPendingAgeSeconds) FROM OutboxLag WHERE appName = '${local.app}'"
      operator    = "below"
      threshold   = 0
      window      = 60
      duration    = 60
      occurrences = "all"
      expiration  = 180
      open_exp    = true
      close_exp   = false
      fill        = "none"
    }
  }
}

# Pendiente: "Wallet lenta (saga)", la de la Lambda. Depende de que la Lambda del Rol 2
# (`energyshark-saga-tareas`, una sola para todas las tareas) exista y emita WalletCallDuration (EMF) y de confirmar el nombre de la métrica con
# SELECT uniques(metricName) FROM Metric WHERE metricName LIKE '%WalletCallDuration%'.
# NRQL de la spec (docs/alertas.md § Wallet lenta), umbral p95 > 5000 ms durante 5 min:
#   SELECT percentile(numeric(WalletCallDuration), 95) FROM Log WHERE event = 'WalletCall'
# o, si llega como métrica:
#   SELECT average(aws.energyshark.WalletCallDuration) FROM Metric

resource "newrelic_nrql_alert_condition" "e3" {
  for_each = local.condiciones

  account_id  = var.newrelic_account_id
  policy_id   = newrelic_alert_policy.e3.id
  type        = "static"
  name        = each.value.name
  description = each.value.description
  enabled     = true

  aggregation_window           = each.value.window
  aggregation_method           = "event_flow"
  aggregation_delay            = 120
  violation_time_limit_seconds = 86400

  fill_option                    = each.value.fill
  expiration_duration            = each.value.expiration
  open_violation_on_expiration   = each.value.open_exp
  close_violations_on_expiration = each.value.close_exp

  nrql {
    query = each.value.query
  }

  critical {
    operator              = each.value.operator
    threshold             = each.value.threshold
    threshold_duration    = each.value.duration
    threshold_occurrences = each.value.occurrences
  }
}

# --- Destinos y canales ---

resource "newrelic_notification_destination" "correo" {
  account_id = var.newrelic_account_id
  name       = "EnergyShark E3 correo"
  type       = "EMAIL"

  property {
    key   = "email"
    value = join(",", var.budget_emails)
  }
}

resource "newrelic_notification_destination" "feed" {
  account_id = var.newrelic_account_id
  name       = "EnergyShark E3 feed"
  type       = "WEBHOOK"

  property {
    key   = "url"
    value = var.alerts_webhook_url
  }

  auth_custom_header {
    key   = "Authorization"
    value = "Bearer ${var.alerts_webhook_token}"
  }
}

resource "newrelic_notification_channel" "correo" {
  account_id     = var.newrelic_account_id
  name           = "EnergyShark E3 correo"
  type           = "EMAIL"
  destination_id = newrelic_notification_destination.correo.id
  product        = "IINT"

  property {
    key   = "subject"
    value = "{{ issueTitle }}"
  }
}

resource "newrelic_notification_channel" "feed" {
  account_id     = var.newrelic_account_id
  name           = "EnergyShark E3 feed"
  type           = "WEBHOOK"
  destination_id = newrelic_notification_destination.feed.id
  product        = "IINT"

  # Mismas llaves que el template por defecto de New Relic, que es lo que parsea master en
  # POST /internal/alerts (AlertWebhookIn). Los helpers `json` ya ponen comillas: no envolver.
  property {
    key   = "payload"
    label = "Payload Template"
    value = <<-EOT
      {
        "id": {{ json issueId }},
        "issueUrl": {{ json issuePageUrl }},
        "title": {{ json annotations.title.[0] }},
        "priority": {{ json priority }},
        "state": {{ json state }},
        "alertConditionNames": {{ json accumulations.conditionName }},
        "alertPolicyNames": {{ json accumulations.policyName }},
        "createdAt": {{ createdAt }},
        "updatedAt": {{ updatedAt }}
      }
    EOT
  }
}

# --- Workflow: todo lo que abra la política llega al correo y al feed ---

resource "newrelic_workflow" "e3" {
  account_id            = var.newrelic_account_id
  name                  = "EnergyShark E3"
  muting_rules_handling = "NOTIFY_ALL_ISSUES"

  issues_filter {
    name = "Política EnergyShark E3"
    type = "FILTER"

    predicate {
      attribute = "labels.policyIds"
      operator  = "EXACTLY_MATCHES"
      values    = [newrelic_alert_policy.e3.id]
    }
  }

  destination {
    channel_id            = newrelic_notification_channel.correo.id
    notification_triggers = ["ACTIVATED", "ACKNOWLEDGED", "CLOSED"]
  }

  destination {
    channel_id            = newrelic_notification_channel.feed.id
    notification_triggers = ["ACTIVATED", "CLOSED"]
  }
}
