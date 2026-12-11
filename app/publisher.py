# 발행자. 회면 를 빼고 재생부분만 가져오기. 
# 재생기 = 장비
import time
import pandas as pd
import paho.mqtt.client as mqtt
from collections import deque
import json

from src.config import DATA_PROCESSED, SPLIT_PATH, WINDOW_N, MODEL_PATH, TICK_SEC
from src.quality import load_json

def load_to_json():
    return load_json()
qc_stats = load_to_json()

def load_data(path1, path2):
    return pd.read_csv(path1,index_col = 0), pd.read_csv(path2)
train,train_split = load_data(DATA_PROCESSED,SPLIT_PATH) #데이터 불러오기

def merge(df1,df2):
   return df1.merge(df2[df2['role']=='replay'], on='engine_id')
stream_20 = merge(train, train_split) #replay데이터만 엔진 아이디 기준으로 합치기
engine_cols = sorted(stream_20['engine_id'].unique().tolist()) #엔진id (화면에 번호순으로 보이게 정렬)

replay_data = {}
for x in stream_20['engine_id'].unique(): #딕셔너리로 만듬
    replay_data[x] = stream_20[stream_20['engine_id']==x].sort_values('cycle').reset_index(drop=True)

cursor = {eid: 0 for eid in engine_cols} # 딕셔너리{8(엔진아이디):0(사이클),9:2} : 재생기가 다음에 읽을 행 위치
finished = {eid: False for eid in engine_cols} #엔진별 종료여부
life = {eid: replay_data[eid]['cycle'].max() for eid in engine_cols} # 엔진별 최대 수명



client = mqtt.Client(
    mqtt.CallbackAPIVersion.VERSION2,
    client_id = 'replayer-01',
) #브로커가 발행자를 구분하는 이름
client.connect('localhost', port=1883, keepalive = 60)

client.loop_start() # 루프시작

for eid in engine_cols:
    # 엔진별 종료 여부
    if finished[eid] == True:
        print(f'Engine{eid} 종료')
        continue
    else:
        row = replay_data[eid].iloc[cursor[eid]] #품질검사를 위한 행
        row = row.drop(['RUL','role'])
        client.publish(f'fleet/FD001/engine/{eid}/sensors',row.to_json(),qos=1)
        
        if cursor[eid] == life[eid]-1: #엔진의 현재 수명이 최대수명인지
            finished[eid] = True         # 맞으면 finished을 True로 변경
        else:
            cursor[eid] += 1 #아니면 해당 엔진의 행 +1

time.sleep(1)

client.loop_stop() #루프 멈춤
client.disconnect() #연결 종료

