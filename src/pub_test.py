import paho.mqtt.client as mqtt
import json, time    

client = mqtt.Client(
    mqtt.CallbackAPIVersion.VERSION2,
    client_id = 'replayer-01',
) #브로커가 발행자를 구분하는 이름
client.connect('localhost', port=1883, keepalive = 60)

client.loop_start() # 루프시작

for cycle in range(6): #6번 돌기
    data = {'engine_id':7, 'cycle': cycle, 's2':642.3 + cycle * 0.1}
    client.publish('fleet/FD001/engine/7/sensors',json.dumps(data),qos=1)
    print('보냄 : ', data)
    time.sleep(1)

client.loop_stop() #루프 멈춤
client.disconnect() #연결 종료

