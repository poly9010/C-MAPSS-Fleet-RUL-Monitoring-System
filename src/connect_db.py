import psycopg2
import os
from dotenv import load_dotenv
from src.config import ROOT

load_dotenv(ROOT / '.env') 
sql_sensors = """
insert into sensors (engine_id,cycle,ts,op1,op2,op3,s2,s3,s4,s7,s8,s9,s11,s12,s13,s14,s15,s17,s20,s21)
values (%(engine_id)s,%(cycle)s,to_timestamp(%(ts)s/ 1000.0),%(op1)s,%(op2)s,%(op3)s,%(s2)s,%(s3)s,%(s4)s,%(s7)s,%(s8)s,%(s9)s,%(s11)s,%(s12)s,%(s13)s,%(s14)s,%(s15)s,%(s17)s,%(s20)s,%(s21)s)
on conflict (engine_id, cycle) do nothing
"""
sql_predictions = """
insert into predictions (engine_id,cycle,ts,qc_status,buffer_len,pred_rul,alarm_stage)
values (%(engine_id)s,%(cycle)s,to_timestamp(%(ts)s/ 1000.0),%(qc_status)s,%(buffer_len)s,%(pred_rul)s,%(alarm_stage)s)
on conflict (engine_id,cycle) do nothing
"""
sql_events = """
insert into events (engine_id, cycle, ts, event_type)
values (%(engine_id)s,%(cycle)s,to_timestamp(%(ts)s / 1000.0),%(event_type)s)
on conflict (engine_id,cycle,event_type) do nothing
"""


#sensor 테이블에 행 추가
def insert_sensors(conn,row_list):
    with conn.cursor() as cur:
        cur.executemany(sql_sensors,row_list)

#predictions 테이블에 행 추가
def insert_predictions(conn,row_list):
    with conn.cursor() as cur:
        cur.executemany(sql_predictions,row_list)    

#events 테이블에 행 추가
def insert_events(conn,row):
    with conn.cursor() as cur:
        cur.execute(sql_events,row)

def connect():
    try:
        connection = psycopg2.connect(
        host=os.environ['PG_HOST'],
        port=os.environ['PG_PORT'],
        database=os.environ['PG_DB'],
        user=os.environ['PG_USER'],
        password=os.environ['PG_PASSWORD'],
        )
        print("DB연결 성공 \nhost : localhost, database : fleet, user: fleet_app, password : xxxx")
    except Exception as e :
        print("DB연결 실패 : ", e)
    return connection

def commit(conn):
    try :
        conn.commit()
    except Exception as e:
        print("ROLLBACK : ",e)
        conn.rollback()
        