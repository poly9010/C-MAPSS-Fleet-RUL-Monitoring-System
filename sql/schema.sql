CREATE TABLE IF NOT EXISTS sensors( --센서값 
    engine_id INTEGER NOT NULL, 
    cycle INTEGER NOT NULL,
    ts TIMESTAMPTZ NOT NULL,
    op1 DOUBLE PRECISION,
    op2 DOUBLE PRECISION,
    op3 DOUBLE PRECISION,
    s2 DOUBLE PRECISION,
    s3 DOUBLE PRECISION,
    s4 DOUBLE PRECISION,
    s7 DOUBLE PRECISION,
    s8 DOUBLE PRECISION,
    s9 DOUBLE PRECISION,
    s11 DOUBLE PRECISION,
    s12 DOUBLE PRECISION,
    s13 DOUBLE PRECISION,
    s14 DOUBLE PRECISION,
    s15 DOUBLE PRECISION,
    s17 DOUBLE PRECISION,
    s20 DOUBLE PRECISION,
    s21 DOUBLE PRECISION,
    PRIMARY KEY (engine_id,cycle)
);

CREATE TABLE IF NOT EXISTS predictions ( --예측후 상태 db
    engine_id INTEGER NOT NULL,
    cycle INTEGER NOT NULL,
    ts TIMESTAMPTZ NOT NULL,
    qc_status TEXT NOT NULL, 
    buffer_len INTEGER NOT NULL,
    pred_rul DOUBLE PRECISION,
    alarm_stage INTEGER NOT NULL CHECK(alarm_stage IN (0,1,2)), 
    PRIMARY KEY (engine_id,cycle)
);

CREATE TABLE IF NOT EXISTS events ( --이벤트 발생시 db
    engine_id INTEGER NOT NULL,
    cycle INTEGER NOT NULL,
    ts TIMESTAMPTZ NOT NULL,
    event_type TEXT NOT NULL CHECK(event_type IN ('alarm_0','alarm_1','alarm_2','sensor_check','end')),
    PRIMARY KEY (engine_id,cycle,event_type)
);

/*
insert into sensors (engine_id,cycle,ts)
VALUES (1,1,now())
on conflict (engine_id,cycle) do nothing;

insert into sensors (engine_id,cycle,ts)
VALUES (1,1,now())
on conflict (engine_id,cycle) do nothing;

중복 방지 Test 
*/ 

/*
insert into predictions (engine_id, cycle,ts,qc_status,buffer_len,pred_rul,alarm_stage)
values (3,3,now(),'정상',30,3.1,3);

알람 단계 check Test
*/ 

-- select *
-- from sensors;

-- select *
-- from predictions;

-- drop table sensors;
-- drop table predictions;
-- drop table events;