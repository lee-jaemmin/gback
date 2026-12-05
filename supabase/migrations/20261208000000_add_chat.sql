CREATE TABLE public.chat_rooms (
    id bigserial PRIMARY KEY,
    company_id varchar NOT NULL REFERENCES public.companies (id),
    name varchar(50) NOT NULL,
    is_default boolean NOT NULL DEFAULT false,
    created_by varchar REFERENCES public.users (id) ON DELETE SET NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX ix_chat_rooms_company_id ON public.chat_rooms (company_id);
CREATE UNIQUE INDEX ux_chat_rooms_company_default
    ON public.chat_rooms (company_id) WHERE is_default;

CREATE TABLE public.chat_room_members (
    room_id bigint NOT NULL REFERENCES public.chat_rooms (id) ON DELETE CASCADE,
    user_id varchar NOT NULL REFERENCES public.users (id) ON DELETE CASCADE,
    last_read_message_id bigint NOT NULL DEFAULT 0,
    joined_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (room_id, user_id)
);

CREATE INDEX ix_chat_room_members_user_id ON public.chat_room_members (user_id);

CREATE TABLE public.chat_messages (
    id bigserial PRIMARY KEY,
    room_id bigint NOT NULL REFERENCES public.chat_rooms (id) ON DELETE CASCADE,
    sender_id varchar REFERENCES public.users (id) ON DELETE SET NULL,
    sender_name varchar(50) NOT NULL,
    message_type varchar(10) NOT NULL DEFAULT 'text',
    body text,
    file_path varchar,
    file_name varchar(255),
    file_size integer,
    content_type varchar(100),
    client_msg_id varchar(64),
    deleted_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT ck_chat_messages_type CHECK (message_type IN ('text', 'file'))
);

CREATE INDEX ix_chat_messages_room_id_id ON public.chat_messages (room_id, id DESC);
CREATE UNIQUE INDEX ux_chat_messages_sender_client
    ON public.chat_messages (sender_id, client_msg_id)
    WHERE client_msg_id IS NOT NULL;

-- 기존 매장: '전체' 방 생성 후 현재 직원 전원을 멤버로 추가
INSERT INTO public.chat_rooms (company_id, name, is_default)
SELECT id, '전체', true FROM public.companies;

INSERT INTO public.chat_room_members (room_id, user_id)
SELECT r.id, u.id
FROM public.chat_rooms r
JOIN public.users u ON u.company_id = r.company_id
WHERE r.is_default
  AND u.role IS DISTINCT FROM 'customer';
