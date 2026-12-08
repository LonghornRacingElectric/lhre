-- PostgreSQL migration for an existing public.drive_day table.
-- One record per physical tire set. The code is the trackside label.
BEGIN;

CREATE TABLE public.tire_set (
    tire_set_id   smallserial PRIMARY KEY,
    code          text        NOT NULL UNIQUE,
    nickname      text,
    manufacturer  text,
    compound      text,
    size          text,
    rim_set       text,
    durometer_new real,       -- Shore A
    acquired_date date,
    retired       boolean     NOT NULL DEFAULT false,
    notes         text
);

-- Existing runs and unrecorded measurements can use NULL.
-- FL/FR/RL/RR mean front-left, front-right, rear-left, and rear-right.
ALTER TABLE public.drive_day
    ADD COLUMN tire_set_id smallint,
    ADD COLUMN tire_temp_fl_pre_c  real,
    ADD COLUMN tire_temp_fr_pre_c  real,
    ADD COLUMN tire_temp_rl_pre_c  real,
    ADD COLUMN tire_temp_rr_pre_c  real,
    ADD COLUMN tire_temp_fl_post_c real,
    ADD COLUMN tire_temp_fr_post_c real,
    ADD COLUMN tire_temp_rl_post_c real,
    ADD COLUMN tire_temp_rr_post_c real,
    ADD CONSTRAINT drive_day_tire_set_fk
        FOREIGN KEY (tire_set_id)
        REFERENCES public.tire_set (tire_set_id)
        ON DELETE RESTRICT;

CREATE INDEX drive_day_tire_set_id_idx
    ON public.drive_day (tire_set_id);

COMMIT;
