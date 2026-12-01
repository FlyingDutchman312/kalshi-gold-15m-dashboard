create table public.gold_runtime_health (
 component text primary key check(component='gold-observation'),
 observed_at timestamptz not null, started_at timestamptz not null,
 revision text check(revision is null or revision ~ '^[a-fA-F0-9]{40,64}$'),
 evidence jsonb not null check(jsonb_typeof(evidence)='object' and octet_length(evidence::text)<=8192),
 safety jsonb not null check(jsonb_typeof(safety)='object' and octet_length(safety::text)<=512),
 scope text check(length(scope)<=256), check(started_at<=observed_at)
);
alter table public.gold_runtime_health enable row level security;
revoke all on public.gold_runtime_health from public,anon,authenticated,service_role,rcc_reader;
grant select,insert,update on public.gold_runtime_health to service_role;
create view rcc_private.snapshot_runtime_v3 with (security_barrier=true) as
select s.snapshot || jsonb_build_object(
 'gold_runtime',(select jsonb_build_object('component',h.component,'observed_at',h.observed_at,'started_at',h.started_at,'revision',h.revision,
 'evidence',(select coalesce(jsonb_object_agg(k,v),'{}'::jsonb) from jsonb_each(h.evidence) e(k,v) where
 (k in ('discovery_errors','quote_reads','prediction_requests','settlement_checked','settlement_resolved','settlement_cycles','prediction_errors','settlement_errors') and jsonb_typeof(v)='number')
 or (k in ('last_discovery_at','last_open_market_at','last_quote_at','last_prediction_request_at','last_settlement_cycle_at') and jsonb_typeof(v)='string' and (v#>>'{}') ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:.]+(Z|[+]00:00)$')
 or (k='discovery_state' and (v#>>'{}') in ('unknown','open_market','no_open_market','provider_error'))
 or (k='last_error_stage' and (v#>>'{}') in ('discovery','prediction','settlement','processing'))
 or (k='last_error_category' and (v#>>'{}') in ('HTTPError','ConnectionError','Timeout','ReadTimeout','ConnectTimeout','ValueError','KeyError','TypeError','RuntimeError','JSONDecodeError'))),
 'safety',jsonb_build_object('orders_enabled',case when jsonb_typeof(h.safety->'orders_enabled')='boolean' then h.safety->'orders_enabled' end,'real_money_enabled',case when jsonb_typeof(h.safety->'real_money_enabled')='boolean' then h.safety->'real_money_enabled' end))
 from public.gold_runtime_health h where h.component='gold-observation'),
 'gold_inventory',(select jsonb_build_object('rows',count(*),'settled',count(*) filter(where yes_won in (0,1)), 'pending',count(*) filter(where yes_won is null),'matured_pending',count(*) filter(where yes_won is null and close_ts<extract(epoch from statement_timestamp())-120),'invalid',count(*) filter(where yes_won is not null and yes_won not in (0,1)), 'latest',max(observed_at),'latest_settled',max(settled_at),'checked_at',statement_timestamp()) from public.gold_forward_signals)
) as snapshot from rcc_private.snapshot_runtime_v2 s;
revoke all on rcc_private.snapshot_runtime_v3 from public,anon,authenticated,service_role,rcc_reader;
grant select on rcc_private.snapshot_runtime_v3 to rcc_reader;