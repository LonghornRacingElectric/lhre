import os
import pandas as pd
import time
import pickle
import json
import requests
import logging
import sys
from pathlib import Path

with(open("/net_config.json", "r")) as f:
    net_config = json.load(f)

sys.path.append(str(Path(__file__).parents[4]))

from stack.ingest.mqtt_handler import MQTTHandler, MQTTTarget
from analysis.database.paho_testing import DataTester


class LapTimerDataTester(DataTester):
    def add_data_for_gps(self, file: str, delay: float):  # copy-ok: pre-existing when the slop gate went on
        dict = pd.read_csv(file).to_dict(orient='index')
        
        print("DICT: ", dict)
        
        for index, row_dict in dict.items():  # noqa: B007 pre-existing when the lint gate went on
            packet_row = {}
            packet_row["packet_id"] = row_dict["packet_id"]
            packet_row["time"] = round(time.time() * 1000)
            
            dynamics_row = {}
            dynamics_row["packet_id"] = row_dict["packet_id"]
            dynamics_row["gps"] = (float(row_dict["gps_lat"]), float(row_dict["gps_long"]))
            
            print("PACKET ROW: ", packet_row)
            print("DYNAMICS ROW: ", dynamics_row)
            
            self.mqtt.publish('data/packet', pickle.dumps(packet_row))
            self.mqtt.publish('data/dynamics', pickle.dumps(dynamics_row))
            time.sleep(delay)
        return 0
    
    def start_event_with_gate(self, event_id: str, gate: tuple[float, float]):
        config = {"event_id": event_id, "gate": gate, "status": 0, "start_packet": 0}
        self.mqtt.publish('config/test', json.dumps(config))
        return
    
    def test_page_sync(self):
        # self.mqtt.publish(f'page_sync', json.dumps({"laps": [14312, 24321, 34321, 44321]}))
        time = 32423423
        requests.post(f"http://{net_config["PROD_IP"] if net_config["TARGET"] == "PROD" else "localhost"}:5000/new_lap", data={"time": time})  # noqa: S113 pre-existing when the lint gate went on

if __name__ == '__main__':

    logging.basicConfig(level=logging.INFO)
    mqtt = MQTTHandler('lap_timer_tester', target=MQTTTarget.get())
    mqtt.connect()
    dbtest = LapTimerDataTester(mqtt)
    # dbtest.concurrent_tables_test(['thermal', 'dynamics'], 25, .1, rm_cols=['event_id'], mqtt_handler=mqtt)
    # dbtest.single_table_test('packet', 500, .1)
    
    
    dbtest.start_event_with_gate(1, ((30.289727, -97.736346), (30.289604, -97.736272)))
    
    if not os.path.exists("gps_test_data_2.csv"):
        raise FileNotFoundError("File gps_test_data_2.csv not found.")
    
    dbtest.add_data_for_gps("gps_test_data_2.csv", 1)
    # mqtt.disconnect()