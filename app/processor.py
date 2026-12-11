#처리기
import time
import pandas as pd
import paho.mqtt.client as mqtt
from collections import deque
import json
import joblib

from src.config import DATA_PROCESSED, SPLIT_PATH, WINDOW_N, MODEL_PATH, TICK_SEC
from src.quality import load_json, check_row, update_qc_status
from src.predict import predict_fleet
from src.judge import update_alarm, ALARM_NAME

model = joblib.load(MODEL_PATH)
qc_stats = load_json()
inbox = deque()
# 엔진별 상태 (MVP의 session_state와 같음.)
buffer, last_cycle, fail_streak, qc_status = {}, {}, {}, {}
pred, pred_cycle, alarm, alarm_cycle = {}, {}, {}, {}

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

def on_connect(client, userdata, flags, reason_code, prorperties):
    if reason_code.is_failure:
        print('접속 실패 : ',reason_code)
        return
    print('접속 성공')
    client.subscribe('fleet/FD001/engine/+/sensors',qos=1)

# 메시지가 도착할 때마다 자동으로 실행되는 함수
def on_message(client, userdata, msg):
    try:
        inbox.append(json.loads(msg.payload))
    except Exception as e:
        print('처리 실패 : ',repr(e))

def quality_check(msgs): # 현재 inbox에 있는 모든 메세지 품질검사
    new_row = {}
    for item in msgs:
        try:
            eid = int(item['engine_id']) # row의 eid 저장
            
            if eid not in buffer:
                init_engine(eid)
            
            fails = check_row(item,last_cycle[eid],buffer[eid],qc_stats)
            fail_streak[eid],qc_status[eid] = update_qc_status(fails,fail_streak[eid])
            last_cycle[eid] = item['cycle'] # 가장 최근 사이클 저장

            if qc_status[eid] == '정상':
                buffer[eid].append(item)
                new_row[eid] = buffer[eid]

            else:
                print(f'엔진 {eid} 사이클 {int(item["cycle"])} | {qc_status[eid]} {fails}')
        
        except Exception as e:
            print('처리 실패 : ',e)
    
    return new_row
        
def predict(quaility_check_row): #특징계산 및 예측
    result = predict_fleet(model,quaility_check_row)
    return result
    
def set_alarm(result):
    for eid, rul in result.items():
        pred[eid] = rul
        pred_cycle[eid] = buffer[eid][-1]['cycle']
        old = alarm[eid]
        alarm[eid] = update_alarm(old, rul, len(buffer[eid]))
        if alarm[eid] > old:
            if alarm_cycle[eid] is None:
                alarm_cycle[eid] = pred_cycle[eid]          # ★ [eid]
            print(f'🚨 엔진 {eid} : {ALARM_NAME[alarm[eid]]} (예측 RUL {rul:.1f})')
        


client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,client_id = 'processor-01')  # 클라이언트(창구) 만들기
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
                msgs.append(inbox.popleft())                # ★
            except IndexError:                              # ★
                break
        if not msgs:
            continue

        new_row = quality_check(msgs)                       # ★ msgs 전달
        result = predict(new_row)
        set_alarm(result)

        ms = (time.perf_counter() - t0) * 1000              # ★ 성능 확인용
        print(f'배치: 메시지 {len(msgs)}개 · 예측 {len(result)}대 · {ms:.0f}ms · 대기 {len(inbox)}개')
except KeyboardInterrupt:
    print('종료')
finally:
    client.loop_stop()
    client.disconnect()