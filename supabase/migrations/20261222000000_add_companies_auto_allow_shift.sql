-- 입찰 마감 시 최고 입찰 자동 확정 / 확정 예약 10분 미입장 시 노쇼 처리 후 다음 입찰 확정. 기존 매장은 꺼진 상태로 유지.
ALTER TABLE public.companies
ADD COLUMN auto_allow boolean NOT NULL DEFAULT false,
ADD COLUMN auto_shift boolean NOT NULL DEFAULT false;
