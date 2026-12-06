-- 입찰 운영 요일 (ISO weekday: 1=월 ... 7=일). 기존 매장은 매일 입찰 운영으로 유지.
ALTER TABLE public.companies
ADD COLUMN bid_days json NOT NULL DEFAULT '[1,2,3,4,5,6,7]'::json;
