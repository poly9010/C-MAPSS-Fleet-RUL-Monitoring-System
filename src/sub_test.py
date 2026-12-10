import paho.mqtt.client as mqtt
import json

def on_connect(client, userdata, flags, reason_code, prorperties):
    if reason_code.is_failure:
        print('접속 실패 : ',reason_code)
        return
    print('접속 성공')
    client.subscribe('fleet/FD001/engine/+/sensors',qos=1)

# 메시지가 도착할 때마다 자동으로 실행되는 함수
def on_message(client, userdata, msg):
    data = json.loads(msg.payload)
    print(f"[{msg.topic}] engine {data['engine_id']} cycle {data['cycle']} s2={data['s2']}")

client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,client_id = 'inference')  # 클라이언트(창구) 만들기
client.on_connect = on_connect
client.on_message = on_message          # 메시지가 오면 위 함수를 실행하도록 등록
client.connect("localhost", 1883,keepalive = 60)       # 내 컴퓨터의 1883번 창구(Mosquitto)에 접속
client.loop_forever()                   # 계속 기다리기 (Ctrl+C로 종료)