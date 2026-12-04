ALTER TABLE public.reservations
ADD COLUMN slip_user_id text;

CREATE INDEX ix_reservations_slip_user_id ON public.reservations (slip_user_id);
