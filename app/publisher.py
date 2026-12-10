# 발행자. 회면 코드와 session_state를 빼고 재생부분만 가져오기
import time
import joblib
import streamlit as st
import pandas as pd
from collections import deque

from src.config import DATA_PROCESSED, SPLIT_PATH, WINDOW_N, MODEL_PATH, TICK_SEC
from src.quality import load_json, check_row, update_qc_status
from src.predict import predict_fleet
from src.judge import update_alarm, ALARM_NAME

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

    
