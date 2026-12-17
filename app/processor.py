#처리기
'''
발행자로부터 받는 메세지 형태(json)

{"engine_id": 8, "cycle": 31, "ts": 1797315793291,   # ts: 발행 시각 (UTC epoch ms, 틱 단위)
 "op1": -0.0007, "op2": -0.0004, "op3": 100.0,
 "s2": 641.82, "s3": 1589.7, "s4": 1400.6, "s7": 554.36, "s8": 2388.06,
 "s9": 9046.19, "s11": 47.47, "s12": 521.66, "s13": 2388.02, "s14": 8138.62,
 "s15": 8.4195, "s17": 392.0, "s20": 39.06, "s21": 23.419}

'''

import json
import time
from collections import deque

import joblib
import pandas as pd
import paho.mqtt.client as mqtt

from src.config import ROOT, WINDOW_N, MODEL_PATH, TICK_SEC
from src.quality import load_json, check_row, update_qc_status
from src.predict import predict_fleet
from src.judge import update_alarm, ALARM_NAME
from src.connect_db import insert_sensors,insert_predictions,insert_events,connect,db_ok

import psycopg2 

OUT_DIR = ROOT / 'reports' / 'mqtt'
OUT_DIR.mkdir(parents=True, exist_ok=True)

model = joblib.load(MODEL_PATH)
qc_stats = load_json()
inbox = deque()   # (종류, 내용). 콜백 스레드가 넣고 메인 루프가 꺼냄

# 엔진별 상태 (MVP의 session_state와 같음)
buffer, last_cycle, fail_streak, qc_status, old_qc_status = {}, {}, {}, {}, {}
pred, pred_cycle, alarm, alarm_cycle = {}, {}, {}, {}
life, finished = {}, {}   # 종료 메시지로 채움 (처리기는 수명을 미리 모름)
pred_log = []      
def init_engine(eid):
    """처음 보는 엔진이면 상태를 만들어 줌 (처리기는 엔진 목록을 미리 모름)"""
    buffer[eid] = deque(maxlen=WINDOW_N)
    last_cycle[eid] = None
    fail_streak[eid] = 0
    qc_status[eid] = '정상'
    pred[eid] = None
    pred_cycle[eid] = None
    alarm[eid] = 0
    alarm_cycle[eid] = None
    life[eid] = None
    finished[eid] = False
    old_qc_status[eid] = None

def on_connect(client, userdata, flags, reason_code, prorperties):
    if reason_code.is_failure:
        print('접속 실패 : ',reason_code)
        return
    print('접속 성공')
    client.subscribe([('fleet/FD001/engine/+/sensors',1),
                      ('fleet/FD001/engine/+/status',1)]
                    )

# 메시지가 도착할 때마다 자동으로 실행되는 함수
def on_message(client, userdata, msg):
    try:
        kind = 'status' if msg.topic.endswith('/status') else 'sensor' #상태,sensor값 함께 저장
        inbox.append((kind, json.loads(msg.payload)))

    except Exception as e:
        print('처리 실패 : ',repr(e))

def round_split(sensors): # 만약 대기 걸린 메세지에 [엔진8 사이클100, 엔진9 사이클100, 엔진8 사이클101, 엔진9 사이클101, 엔진10 사이클100] 이런식으로 들어가있다면
    # 엔진마다 한 행씩만 한번의 라운드에 들어가도록 처리
    
    rounds = []
    for item in sensors:
        eid = int(item['engine_id'])
        for r in rounds:
            if eid not in r:
                r[eid] = item
                break
        else:
            rounds.append({eid:item})
    
    return rounds

def process_round(rows): # 현재 inbox에 있는 모든 메세지 품질검사
    new_row = {}
    # data_list = []
    ts_dic = {}
    for eid,item in rows.items():
        if eid not in buffer:
            init_engine(eid)

        # 중복(Qos 1) : 이미 처리한 사이클이면 버림
        if last_cycle[eid] is not None and item["cycle"] <= last_cycle[eid]:
            print(f'엔진 {eid} 사이클 {item["cycle"]} | 중복 무시')
            continue

        data_format = dict(item)
        ts_dic[eid] = data_format['ts']
        sensors_storage.append(data_format)
        # data_list.append(data_format)

        fails = check_row(item,last_cycle[eid],buffer[eid],qc_stats)
        old_qc_status[eid] = qc_status[eid]
        fail_streak[eid],qc_status[eid] = update_qc_status(fails,fail_streak[eid])
        last_cycle[eid] = item["cycle"] # 가장 최근 사이클 저장

        if qc_status[eid] == '정상':
            buffer[eid].append(item)
            new_row[eid] = buffer[eid]
        else:
            if old_qc_status[eid] != '센서 점검 필요' and qc_status[eid] == '센서 점검 필요':
                events_storage.append({'engine_id':eid,'cycle':last_cycle[eid],'ts':ts_dic[eid],'event_type':'sensor_check'})
                #insert_events(conn,{'engine_id':eid,'cycle':last_cycle[eid],'ts':ts_dic[eid],'event_type':'sensor_check'})
            print(f'엔진 {eid} 사이클 {int(item["cycle"])} | {qc_status[eid]} {fails}')
        
    #sensors 테이블에 insert
    # insert_sensors(conn,data_list)
        
    result = predict_fleet(model,new_row)
    predictions_data_list = []

    for eid, rul in result.items():
        pred[eid] = rul
        pred_cycle[eid] = buffer[eid][-1]['cycle']
        pred_log.append((eid,pred_cycle[eid],rul))

        old = alarm[eid]
        alarm[eid] = update_alarm(old, rul, len(buffer[eid]))
        if alarm[eid] > old:
            if alarm_cycle[eid] is None:
                alarm_cycle[eid] = pred_cycle[eid]          # ★ [eid]
            #event 발생 - events db insert
            events_storage.append(dict({'engine_id':eid,'cycle':pred_cycle[eid],'ts':ts_dic[eid],'event_type':f'alarm_{alarm[eid]}'}))
            # insert_events(conn,dict({'engine_id':eid,'cycle':pred_cycle[eid],'ts':ts_dic[eid],'event_type':f'alarm_{alarm[eid]}'}))
            print(f'🚨 엔진 {eid} : {ALARM_NAME[alarm[eid]]} (예측 RUL {rul:.1f})')
        
        # predictions_data_format = dict({'engine_id':eid,'cycle':pred_cycle[eid],'ts':ts_dic[eid],
        #                            'qc_status':qc_status[eid],'buffer_len':len(buffer[eid]),'pred_rul':result[eid],'alarm_stage':alarm[eid]})
        predictions_storage.append(dict({'engine_id':eid,'cycle':pred_cycle[eid],'ts':ts_dic[eid],
                                   'qc_status':qc_status[eid],'buffer_len':len(buffer[eid]),'pred_rul':result[eid],'alarm_stage':alarm[eid]}))
        # predictions_data_list.append(predictions_data_format)
    
    #predictions 테이블에 insert
    # insert_predictions(conn,predictions_data_list)
    
    return len(result)

def handle_status(item):
    # 종료 메세지 : 마지막 사이클 = 수명(고장시점)
    eid = int(item['engine_id'])
    if eid not in buffer:
        init_engine(eid)
    life[eid] = item['last_cycle']
    finished[eid] = True
    events_storage.append(dict({'engine_id':eid,'cycle':life[eid],'ts':item['ts'],'event_type':'end'}))
    # insert_events(conn,dict({'engine_id':eid,'cycle':life[eid],'ts':item['ts'],'event_type':'end'}))
    if alarm_cycle[eid] is None:
        print(f'엔진 {eid} 고장 (사이클 {life[eid]}) & 알람 없이 고장')
    else :
        print(f'엔진 {eid} 고장 (사이클 {life[eid]}) & {life[eid] - alarm_cycle[eid]} 사이클 전 첫 알람')



def save_results():
    # 엔진별 결과표 출력 + 저장
    rows = []
    for eid in sorted(buffer):
        lead = None
        if alarm_cycle[eid] is not None and life[eid] is not None:
            lead = life[eid] - alarm_cycle[eid]   # 첫 알람 때의 실제 RUL

        rows.append({'engine_id': eid, 'alarm_cycle': alarm_cycle[eid],
                     'life': life[eid], 'lead': lead, 'final_stage': alarm[eid]})
    df = pd.DataFrame(rows)
    print(df.to_string(index=False))
    df.to_csv(OUT_DIR / 'mqtt_alarms.csv', index=False)
    pd.DataFrame(pred_log, columns=['engine_id', 'cycle', 'pred']) \
      .to_csv(OUT_DIR / 'mqtt_pred.csv', index=False)
    print(f'저장 : {OUT_DIR}')


client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,client_id = 'processor-01')  # 클라이언트(창구) 만들기

# 시작할 때 DB가 없으면 설정 문제(.env, 서버 미실행) → 바로 종료해서 알림
# (실행 도중 DB가 끊기는 경우는 아래 메인 루프에서 저장만 건너뛰고 계속 진행)
conn = connect()
if conn is None:
    raise SystemExit('DB 연결 실패 : 처리기를 종료합니다')
print('DB 연결 성공')

client.on_connect = on_connect
client.on_message = on_message          # 메시지가 오면 위 함수를 실행하도록 등록
client.connect("localhost", 1883,keepalive = 60)       # 내 컴퓨터의 1883번 창구(Mosquitto)에 접속
client.loop_start()                   # 새로운 스레드 

try:
    while True:
        time.sleep(TICK_SEC)
        t0 = time.perf_counter()

        msgs = []
        while True:
            try:
                msgs.append(inbox.popleft())
            except IndexError:
                break
        if not msgs:
            continue

        # 이번 틱에 저장할 행 (process_round, handle_status가 채움)
        sensors_storage = []
        predictions_storage = []
        events_storage = []

        sensors = [d for k,d in msgs if k == 'sensor']
        status = [d for k,d in msgs if k == 'status']
        rounds = round_split(sensors)

        # ① 판단 : DB 상태와 무관하게 항상 실행
        n_pred = sum(process_round(r) for r in rounds)
        for s in status:
            handle_status(s)

        # ② 저장 : 실패해도 이번 틱 저장만 포기 (판단 결과는 이미 반영됨)
        if not db_ok(conn):
            print('DB 연결 재시도')
            conn = connect()

        if db_ok(conn):
            try:
                insert_sensors(conn,sensors_storage)
                insert_predictions(conn,predictions_storage)
                insert_events(conn,events_storage)
                conn.commit()   # 틱당 1회 commit → Grafana 실시간 반영
            except psycopg2.Error as e:
                if db_ok(conn):
                    conn.rollback()
                    print('insert Error 발생 : Rollback :', e)
                else:
                    print('DB 연결 끊김 : 이번 틱 저장 건너뜀 :', e)
        else:
            print('DB 미연결 : 이번 틱 저장 건너뜀')

        ms = (time.perf_counter() - t0) * 1000
        print(f'배치: 메시지 {len(msgs)}개 · 라운드 {len(rounds)} · 예측 {n_pred}건 · '
              f'{ms:.0f}ms · 대기 {len(inbox)}개')

        if finished and all(finished.values()):   # 받은 엔진이 모두 끝나면 종료
            print('모든 엔진 종료')
            break

except KeyboardInterrupt:
    print('종료')

finally:
    client.loop_stop()
    client.disconnect()
    if db_ok(conn):
        conn.close()
    save_results()   # 검증 기준(mqtt_pred.csv, mqtt_alarms.csv)