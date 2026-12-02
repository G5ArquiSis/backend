-- Evidencia de producción para los post-mortems de AD4, AD5 y AD6 (RDOC01 de la E3).
--
-- Solo lee: no escribe ni bloquea nada. Cada bloque mide lo que prometía el escenario de su
-- ADR. Correrlo contra la base de producción desde la EC2 (copiar antes el archivo, por ejemplo
-- a /tmp/evidencia_postmortems.sql):
--
--   sudo docker exec -i energyshark-e1-postgres-1 psql -U energyshark -d energyshark \
--     -v desde=2026-10-20 -v hasta=2026-11-21 < /tmp/evidencia_postmortems.sql > evidencia.txt
--
-- `desde` y `hasta` acotan la operación de la E2 (por defecto, los últimos 30 días). La salida
-- se pega en la sección "Post-mortem" de cada ADR (docs/adr/0004 a 0006).

\if :{?desde}
\else
  SELECT (now() - interval '30 days')::date::text AS desde \gset
\endif
\if :{?hasta}
\else
  SELECT now()::text AS hasta \gset
\endif
\pset footer off

\echo '########## AD4 · Serialización de la aceptación de bids ##########'

\echo '== AD4.1 Bids recibidos por la oferta de TAL, por resultado'
SELECT status, coalesce(reason, '') AS motivo, count(*) AS bids, sum(quantity) AS kwh
FROM seller_bids
WHERE created_at BETWEEN :'desde'::timestamptz AND :'hasta'::timestamptz
GROUP BY 1, 2 ORDER BY 3 DESC;

\echo '== AD4.2 Bids simultáneos: pares sobre la misma oferta con menos de 1 s de diferencia'
\echo '   (concurrentes = dos ciudades compitiendo; con_rechazo = al menos uno fue QUANTITY_UNAVAILABLE)'
WITH pares AS (
  SELECT a.offer_id, a.id AS primero, b.id AS segundo,
         extract(epoch FROM b.created_at - a.created_at) * 1000 AS ms,
         a.quantity + b.quantity AS kwh_juntos,
         'QUANTITY_UNAVAILABLE' IN (coalesce(a.reason, ''), coalesce(b.reason, '')) AS con_rechazo
  FROM seller_bids a
  JOIN seller_bids b ON b.offer_id = a.offer_id AND b.id > a.id
                    AND b.created_at - a.created_at < interval '1 second'
                    AND a.buyer_city <> b.buyer_city
  WHERE a.created_at BETWEEN :'desde'::timestamptz AND :'hasta'::timestamptz
)
SELECT count(*) AS pares_concurrentes,
       count(DISTINCT offer_id) AS ofertas,
       count(*) FILTER (WHERE con_rechazo) AS con_rechazo,
       round(min(ms)::numeric, 1) AS min_ms,
       round(percentile_cont(0.5) WITHIN GROUP (ORDER BY ms)::numeric, 1) AS p50_ms
FROM pares;

\echo '== AD4.3 Invariante: nunca se liquidó más que la cantidad ofrecida (sobrevendidas debe ser 0)'
SELECT count(*) AS ofertas_con_liquidaciones,
       count(*) FILTER (WHERE liquidado > ofrecido) AS sobrevendidas,
       sum(liquidado) AS kwh_liquidados,
       sum(ofrecido) AS kwh_ofrecidos
FROM (SELECT o.offer_id, o.quantity AS ofrecido,
             coalesce(sum(b.quantity) FILTER (WHERE b.status = 'settled'), 0) AS liquidado
      FROM seller_offers o
      LEFT JOIN seller_bids b ON b.offer_id = o.offer_id
      WHERE o.created_at BETWEEN :'desde'::timestamptz AND :'hasta'::timestamptz
        AND o.offer_id IS NOT NULL
      GROUP BY o.offer_id, o.quantity) AS por_oferta
WHERE liquidado > 0;

\echo '== AD4.4 Reservas retenidas: bids que quedaron sin estado terminal al cerrar su ciclo'
SELECT b.status, count(*) AS bids, sum(b.quantity) AS kwh_retenidos,
       min(b.cycle_id) AS primer_ciclo, max(b.cycle_id) AS ultimo_ciclo
FROM seller_bids b
JOIN cycle_ledger c ON c.cycle_id = b.cycle_id
WHERE b.status IN ('reserved', 'proposed', 'wallet_error', 'processing', 'pending')
  AND c.valid_until < now()
  AND b.created_at BETWEEN :'desde'::timestamptz AND :'hasta'::timestamptz
GROUP BY 1 ORDER BY 2 DESC;

\echo '== AD4.5 Tiempos de la coreografía del vendedor (segundos)'
SELECT count(*) AS bids_reservados,
       round(percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch FROM reserved_at - created_at))::numeric, 1) AS p50_bid_a_reserva,
       round(percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch FROM proposal_attempted_at - reserved_at))::numeric, 1) AS p50_reserva_a_propuesta,
       round(percentile_cont(0.95) WITHIN GROUP (ORDER BY extract(epoch FROM proposal_attempted_at - reserved_at))::numeric, 1) AS p95_reserva_a_propuesta,
       round(percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch FROM updated_at - created_at))::numeric, 1) AS p50_bid_a_ultimo_cambio
FROM seller_bids
WHERE reserved_at IS NOT NULL
  AND created_at BETWEEN :'desde'::timestamptz AND :'hasta'::timestamptz;

\echo '== AD4.6 Bids repetidos por el comprador (mismo idpk): se registran como duplicados y no reciben otra respuesta'
SELECT count(*) AS bids_duplicados, count(DISTINCT idpk) AS idpk_distintos,
       count(DISTINCT sender_city) AS ciudades
FROM message_log
WHERE category = 'duplicate' AND message_type = 'bid'
  AND received_at BETWEEN :'desde'::timestamptz AND :'hasta'::timestamptz;

\echo '########## AD5 · Consistencia entre el ledger local y la wallet ##########'

\echo '== AD5.1 Eventos de la wallet aplicados, por tipo'
SELECT event_type, count(*) AS eventos
FROM wallet_events
WHERE received_at BETWEEN :'desde'::timestamptz AND :'hasta'::timestamptz
GROUP BY 1 ORDER BY 2 DESC;

\echo '== AD5.2 Eventos de la wallet repetidos (mismo idpk): llegaron y no se volvieron a aplicar'
SELECT message_type, count(*) AS duplicados
FROM message_log
WHERE category = 'duplicate'
  AND message_type IN ('swap-proposed', 'swap-settled', 'swap-rejected', 'swap-expired',
                       'swap-cancelled', 'trade-recorded', 'imbalance-settlement')
  AND received_at BETWEEN :'desde'::timestamptz AND :'hasta'::timestamptz
GROUP BY 1 ORDER BY 2 DESC;

\echo '== AD5.3 Eventos fuera de orden: trade-recorded o swap-settled recibidos antes que el evento previo del mismo swap'
WITH primeros AS (
  SELECT swap_id,
         min(received_at) FILTER (WHERE event_type = 'swap-proposed') AS propuesto,
         min(received_at) FILTER (WHERE event_type = 'swap-settled') AS liquidado,
         min(received_at) FILTER (WHERE event_type = 'trade-recorded') AS registrado
  FROM wallet_events
  WHERE swap_id IS NOT NULL
    AND received_at BETWEEN :'desde'::timestamptz AND :'hasta'::timestamptz
  GROUP BY swap_id
)
SELECT count(*) AS swaps,
       count(*) FILTER (WHERE liquidado < propuesto) AS liquidado_antes_que_propuesto,
       count(*) FILTER (WHERE registrado < liquidado) AS trade_antes_que_liquidado,
       count(*) FILTER (WHERE propuesto IS NOT NULL AND liquidado IS NULL) AS sin_liquidar
FROM primeros;

\echo '== AD5.4 Saldo local frente a GET /balance: conciliaciones, y las del cierre de cada ciclo'
WITH conciliaciones AS (
  SELECT r.cycle_id,
         EXISTS (SELECT 1 FROM jsonb_each(r.delta) AS activo, jsonb_each_text(activo.value) AS campo
                 WHERE campo.value ~ '^-?[0-9.]+$' AND campo.value::numeric <> 0) AS con_diferencia,
         r.checked_at >= c.report_due_at
           AND r.checked_at < c.report_due_at + interval '3 minutes' AS al_cierre
  FROM wallet_reconciliations r
  LEFT JOIN cycle_ledger c ON c.cycle_id = r.cycle_id
  WHERE r.checked_at BETWEEN :'desde'::timestamptz AND :'hasta'::timestamptz
)
SELECT coalesce(al_cierre, false) AS al_cierre, count(*) AS conciliaciones,
       count(*) FILTER (WHERE con_diferencia) AS con_diferencia,
       count(DISTINCT cycle_id) FILTER (WHERE con_diferencia) AS ciclos_con_diferencia
FROM conciliaciones GROUP BY 1 ORDER BY 1;

\echo '== AD5.5 Las diferencias del cierre, una por una (para explicar cada delta)'
SELECT r.cycle_id, r.checked_at, r.delta, r.entries_imported
FROM wallet_reconciliations r
JOIN cycle_ledger c ON c.cycle_id = r.cycle_id
WHERE r.checked_at >= c.report_due_at AND r.checked_at < c.report_due_at + interval '3 minutes'
  AND r.checked_at BETWEEN :'desde'::timestamptz AND :'hasta'::timestamptz
  AND EXISTS (SELECT 1 FROM jsonb_each(r.delta) AS activo, jsonb_each_text(activo.value) AS campo
              WHERE campo.value ~ '^-?[0-9.]+$' AND campo.value::numeric <> 0)
ORDER BY r.checked_at LIMIT 20;

\echo '== AD5.6 Asientos oficiales importados desde GET /statement, por tipo'
SELECT kind, asset, count(*) AS asientos, sum(amount) AS total
FROM wallet_statements s
JOIN cycle_ledger c ON c.cycle_id = s.cycle_id
WHERE c.created_at BETWEEN :'desde'::timestamptz AND :'hasta'::timestamptz
GROUP BY 1, 2 ORDER BY 1, 2;

\echo '== AD5.7 Reportes: ciclos con reporte, corregidos por un cambio de saldo (otro idpk) y reenviados tras REPORT_TOO_EARLY (mismo idpk)'
WITH reportes AS (
  SELECT payload ->> 'cycleId' AS cycle_id, count(*) AS enviados,
         count(DISTINCT payload ->> 'idpk') AS idpk_distintos
  FROM outbox
  WHERE payload ->> 'type' = 'negotiation-report'
    AND created_at BETWEEN :'desde'::timestamptz AND :'hasta'::timestamptz
  GROUP BY 1
)
SELECT (SELECT count(*) FROM cycle_ledger
        WHERE opened AND valid_until < now()
          AND created_at BETWEEN :'desde'::timestamptz AND :'hasta'::timestamptz) AS ciclos_que_debian_reporte,
       (SELECT count(*) FROM cycle_ledger
        WHERE opened AND valid_until < now() AND report_sent_at IS NOT NULL AND report_error IS NULL
          AND created_at BETWEEN :'desde'::timestamptz AND :'hasta'::timestamptz) AS con_reporte_enviado_sin_error,
       count(*) FILTER (WHERE idpk_distintos > 1) AS ciclos_con_reporte_corregido,
       count(*) FILTER (WHERE enviados > idpk_distintos) AS ciclos_con_reenvio_mismo_idpk,
       coalesce(max(enviados), 0) AS max_envios_en_un_ciclo
FROM reportes;

\echo '########## AD6 · Estrategia como configuración versionada ##########'

\echo '== AD6.1 Versiones de estrategia creadas en el periodo'
SELECT v.version, v.created_at,
       v.config ->> 'buy_wait_span_seconds' AS span_s,
       v.config ->> 'price_mode' AS precio,
       v.config ->> 'bid_acceptance_policy' AS aceptacion,
       (SELECT min(s.cycle_id) FROM cycle_strategy_snapshots s WHERE s.strategy_version_id = v.id) AS primer_ciclo_que_la_uso,
       (SELECT count(*) FROM cycle_strategy_snapshots s WHERE s.strategy_version_id = v.id) AS ciclos
FROM strategy_versions v
WHERE v.created_at BETWEEN :'desde'::timestamptz AND :'hasta'::timestamptz
ORDER BY v.version;

\echo '== AD6.2 Cambios a mitad de ciclo: el ciclo abierto debe conservar la versión con que partió (aplicadas_a_mitad debe ser 0)'
WITH aperturas AS (
  SELECT cycle_id, min(created_at) AS abierto
  FROM ledger_events WHERE kind = 'status-statement'
  GROUP BY cycle_id
), cambios AS (
  SELECT v.version, v.created_at AS creada, c.cycle_id, sv.version AS version_del_ciclo,
         s.created_at AS snapshot_en
  FROM strategy_versions v
  JOIN aperturas a ON v.created_at > a.abierto
  JOIN cycle_ledger c ON c.cycle_id = a.cycle_id AND v.created_at < c.valid_until
  JOIN cycle_strategy_snapshots s ON s.cycle_id = c.cycle_id
  JOIN strategy_versions sv ON sv.id = s.strategy_version_id
  WHERE v.created_at BETWEEN :'desde'::timestamptz AND :'hasta'::timestamptz
)
SELECT count(*) AS cambios_con_ciclo_abierto,
       count(*) FILTER (WHERE version_del_ciclo >= version) AS aplicadas_a_mitad
FROM cambios;
WITH aperturas AS (
  SELECT cycle_id, min(created_at) AS abierto
  FROM ledger_events WHERE kind = 'status-statement'
  GROUP BY cycle_id
), cambios AS (
  SELECT v.version, v.created_at AS creada, c.cycle_id, sv.version AS version_del_ciclo,
         s.created_at AS snapshot_en
  FROM strategy_versions v
  JOIN aperturas a ON v.created_at > a.abierto
  JOIN cycle_ledger c ON c.cycle_id = a.cycle_id AND v.created_at < c.valid_until
  JOIN cycle_strategy_snapshots s ON s.cycle_id = c.cycle_id
  JOIN strategy_versions sv ON sv.id = s.strategy_version_id
  WHERE v.created_at BETWEEN :'desde'::timestamptz AND :'hasta'::timestamptz
)
SELECT cycle_id, version AS version_creada_a_mitad, creada, version_del_ciclo, snapshot_en
FROM cambios WHERE version_del_ciclo >= version ORDER BY creada LIMIT 10;

\echo '== AD6.3 Ciclos con mercado: con snapshot, y snapshot tomado al llegar el status-statement'
SELECT count(*) AS ciclos_con_mercado,
       count(s.cycle_id) AS con_snapshot,
       count(*) FILTER (WHERE s.created_at - e.created_at < interval '5 seconds') AS snapshot_al_abrir
FROM ledger_events e
LEFT JOIN cycle_strategy_snapshots s ON s.cycle_id = e.cycle_id
WHERE e.kind = 'status-statement' AND e.payload -> 'data' ? 'market'
  AND e.created_at BETWEEN :'desde'::timestamptz AND :'hasta'::timestamptz;

\echo '== AD6.4 El span de los bids coincide con el del snapshot de su ciclo (distinto debe ser 0)'
SELECT count(DISTINCT b.cycle_id) AS ciclos_con_bids,
       count(*) AS bids,
       count(*) FILTER (WHERE b.span_seconds IS DISTINCT FROM (s.config ->> 'buy_wait_span_seconds')::int) AS distinto
FROM market_bids b
JOIN cycle_strategy_snapshots s ON s.cycle_id = b.cycle_id
WHERE b.created_at BETWEEN :'desde'::timestamptz AND :'hasta'::timestamptz;
