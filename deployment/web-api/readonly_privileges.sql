-- No business data changes. Repeatable least-privilege grants for this service.
BEGIN;
REVOKE ALL PRIVILEGES ON public.user_sheets, public.funnel_daily,
    public.ad_campaign_daily, public.warehouse_snapshot,
    public.finance_detailed_daily, public.client_sync_progress
    FROM primeseller_web_readonly;
GRANT SELECT (id,telegram_id,cabinet_name,seller_sid,spreadsheet_id,spreadsheet_url,
    client_id,is_active,created_at,updated_at)
    ON public.user_sheets TO primeseller_web_readonly;
GRANT SELECT (spreadsheet_id,nm_id,vendor_code,brand,subject,created_at,updated_at,
    report_date,order_count,order_sum,open_count,cart_count,buyout_count,buyout_sum,
    cancel_count,spp_discount,spp_price)
    ON public.funnel_daily TO primeseller_web_readonly;
GRANT SELECT (spreadsheet_id,nm_id,report_date,advert_type,spend,views,clicks,atbs,shks,cpm,updated_at)
    ON public.ad_campaign_daily TO primeseller_web_readonly;
GRANT SELECT (spreadsheet_id,report_date,updated_at)
    ON public.warehouse_snapshot TO primeseller_web_readonly;
GRANT SELECT (spreadsheet_id,rr_date,updated_at)
    ON public.finance_detailed_daily TO primeseller_web_readonly;
GRANT SELECT (client_id,checkpoint_json)
    ON public.client_sync_progress TO primeseller_web_readonly;
COMMIT;
