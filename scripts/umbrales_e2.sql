-- Datos de la E2 para fijar los umbrales de las alertas de la E3 (docs/alertas.md).
--
-- Solo lee: no escribe ni bloquea nada. Correrlo contra la base de producción desde la EC2
-- (el repo no está en la EC2: copiar este archivo, por ejemplo a /tmp/umbrales_e2.sql):
--
--   sudo docker exec -i energyshark-e1-postgres-1 \
--     psql -U energyshark -d energyshark -v desde=2026-10-20 -v hasta=2026-11-21 < /tmp/umbrales_e2.sql
--
-- En local, contra el stack de docker compose: `docker compose exec -T postgres psql ...`.
--
-- `desde` y `hasta` acotan el periodo de la E2 (por defecto, los últimos 30 días). Los
-- resultados van a la columna "Medido en la E2" de docs/alertas.md.

\if :{?desde}
\else
  SELECT (now() - interval '30 days')::date::text AS desde \gset
\endif
\if :{?hasta}
\else
  SELECT now()::text AS hasta \gset
\endif
\pset footer off

\echo '== 1. Outbox con atraso: segundos entre que master encola un mensaje y connector confirma que lo publicó'
SELECT count(*) AS publicados,
       round(percentile_cont(0.50) WITHIN GROUP (ORDER BY s)::numeric, 1) AS p50_s,
       round(percentile_cont(0.95) WITHIN GROUP (ORDER BY s)::numeric, 1) AS p95_s,
       round(percentile_cont(0.99) WITHIN GROUP (ORDER BY s)::numeric, 1) AS p99_s,
       round(max(s)::numeric, 1) AS max_s,
       count(*) FILTER (WHERE s > 30) AS sobre_30_s,
       count(*) FILTER (WHERE s > 60) AS sobre_60_s
FROM (SELECT extract(epoch FROM sent_at - created_at) AS s
      FROM outbox
      WHERE sent_at IS NOT NULL AND created_at BETWEEN :'desde'::timestamptz AND :'hasta'::timestamptz) AS publicados;

\echo '   Mensajes que nunca se confirmaron (deberían ser 0 o casi)'
SELECT count(*) AS sin_confirmar FROM outbox
WHERE sent_at IS NULL AND created_at BETWEEN :'desde'::timestamptz AND :'hasta'::timestamptz;

\echo '== 2. Consumidor detenido: silencio en cada cola'
\echo '   city.TAL: minutos entre el primer mensaje de un ciclo y el del siguiente (lo esperable es 20)'
SELECT count(*) AS ciclos,
       round(percentile_cont(0.50) WITHIN GROUP (ORDER BY m)::numeric, 1) AS p50_min,
       round(percentile_cont(0.99) WITHIN GROUP (ORDER BY m)::numeric, 1) AS p99_min,
       round(max(m)::numeric, 1) AS max_min,
       count(*) FILTER (WHERE m > 25) AS huecos_sobre_25_min
FROM (SELECT extract(epoch FROM created_at - lag(created_at) OVER (ORDER BY created_at)) / 60 AS m
      FROM cycle_ledger
      WHERE created_at BETWEEN :'desde'::timestamptz AND :'hasta'::timestamptz) AS huecos
WHERE m IS NOT NULL;

\echo '   market.TAL: ciclos con mercado abierto y cuántos mensajes del mercado llegaron en su ventana'
WITH ventanas AS (
  SELECT cycle_id,
         (payload -> 'data' -> 'market' ->> 'opensAt')::timestamptz AS abre,
         (payload -> 'data' -> 'market' ->> 'closesAt')::timestamptz AS cierra
  FROM ledger_events
  WHERE kind = 'status-statement' AND payload -> 'data' -> 'market' ? 'closesAt'
    AND created_at BETWEEN :'desde'::timestamptz AND :'hasta'::timestamptz
), por_ciclo AS (
  SELECT v.cycle_id,
         count(m.id) FILTER (WHERE m.payload ->> 'type' IN ('offer', 'offer-updated', 'offer-withdrawn')) AS ofertas,
         max(extract(epoch FROM m.created_at - v.abre)) AS ultimo_s
  FROM ventanas v
  LEFT JOIN cycle_market_messages m ON m.cycle_id = v.cycle_id
                                   AND m.created_at BETWEEN v.abre AND v.cierra
  GROUP BY v.cycle_id
)
SELECT count(*) AS ciclos_con_mercado,
       count(*) FILTER (WHERE ofertas = 0) AS ciclos_sin_ofertas,
       round(percentile_cont(0.50) WITHIN GROUP (ORDER BY ofertas)::numeric, 1) AS p50_ofertas,
       min(ofertas) AS min_ofertas
FROM por_ciclo;

\echo '== 3. Ledger desviado: conciliaciones con GET /balance y cuántas encontraron diferencias'
WITH conciliaciones AS (
  SELECT r.id, r.cycle_id, r.checked_at,
         EXISTS (SELECT 1 FROM jsonb_each(r.delta) AS activo, jsonb_each_text(activo.value) AS campo
                 WHERE campo.value ~ '^-?[0-9.]+$' AND campo.value::numeric <> 0) AS con_diferencia,
         -- La del cierre: la primera del ciclo después de que venció su reporte.
         r.checked_at < c.report_due_at + interval '3 minutes'
           AND r.checked_at >= c.report_due_at AS al_cierre
  FROM wallet_reconciliations r
  LEFT JOIN cycle_ledger c ON c.cycle_id = r.cycle_id
  WHERE r.checked_at BETWEEN :'desde'::timestamptz AND :'hasta'::timestamptz
)
SELECT coalesce(al_cierre, false) AS al_cierre,
       count(*) AS conciliaciones,
       count(*) FILTER (WHERE con_diferencia) AS con_diferencia,
       round(100.0 * count(*) FILTER (WHERE con_diferencia) / nullif(count(*), 0), 1) AS pct
FROM conciliaciones
GROUP BY 1 ORDER BY 1;

\echo '   Tamaño de las diferencias encontradas, por activo'
SELECT activo.key AS activo, campo.key AS campo, count(*) AS veces,
       max(abs(campo.value::numeric)) AS max_abs,
       round(percentile_cont(0.50) WITHIN GROUP (ORDER BY abs(campo.value::numeric))::numeric, 2) AS p50_abs
FROM wallet_reconciliations r, jsonb_each(r.delta) AS activo, jsonb_each_text(activo.value) AS campo
WHERE r.checked_at BETWEEN :'desde'::timestamptz AND :'hasta'::timestamptz
  AND campo.value ~ '^-?[0-9.]+$' AND campo.value::numeric <> 0
GROUP BY 1, 2 ORDER BY 1, 2;

\echo '== 4. Saga fallando: cómo terminaron los swaps de la E2, por ciclo (línea base de la tasa de fallas)'
WITH swaps AS (
  SELECT swap_id, max(cycle_id) AS cycle_id,
         bool_or(event_type = 'swap-settled') AS liquidado,
         bool_or(event_type IN ('swap-expired', 'swap-cancelled')) AS vencido,
         bool_or(event_type = 'swap-rejected') AS rechazado
  FROM wallet_events
  WHERE swap_id IS NOT NULL AND received_at BETWEEN :'desde'::timestamptz AND :'hasta'::timestamptz
  GROUP BY swap_id
), por_ciclo AS (
  SELECT cycle_id, count(*) AS swaps,
         count(*) FILTER (WHERE NOT liquidado) AS no_liquidados
  FROM swaps GROUP BY cycle_id
)
SELECT count(*) AS ciclos_con_swaps,
       sum(swaps) AS swaps,
       round(100.0 * sum(no_liquidados) / nullif(sum(swaps), 0), 1) AS pct_no_liquidados,
       round(percentile_cont(0.50) WITHIN GROUP (ORDER BY 100.0 * no_liquidados / swaps)::numeric, 1) AS p50_pct_por_ciclo,
       round(percentile_cont(0.90) WITHIN GROUP (ORDER BY 100.0 * no_liquidados / swaps)::numeric, 1) AS p90_pct_por_ciclo,
       round(percentile_cont(0.50) WITHIN GROUP (ORDER BY swaps)::numeric, 1) AS p50_swaps_por_ciclo
FROM por_ciclo;

\echo '   Swaps que seguían abiertos (solo swap-proposed) al terminar su ciclo'
SELECT count(*) AS sin_estado_final
FROM (SELECT swap_id FROM wallet_events
      WHERE swap_id IS NOT NULL AND received_at BETWEEN :'desde'::timestamptz AND :'hasta'::timestamptz
      GROUP BY swap_id
      HAVING bool_and(event_type = 'swap-proposed')) AS abiertos;
