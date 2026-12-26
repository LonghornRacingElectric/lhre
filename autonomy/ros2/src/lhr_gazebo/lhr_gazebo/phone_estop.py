#!/usr/bin/env python3
"""
Let the phone e-stop stop the simulated car (#396). Sim only.

This node stands in for BEVO and its hardware timer. It runs the reference
checker (lhr_phone_estop) on a UDP port of localhost. It starts only with
phone_estop:=true. The launch then moves safety_node's heartbeat to
HEARTBEAT_RAW, and this node passes a heartbeat on only while the checker
feeds. While the checker does not feed, it also publishes the emergency.

So a Stop or a lost link uses the two stop paths that exist. The mission goes
to EMERGENCY, and the heartbeat stop of either plant brakes the car without
the mission manager (#290). If this node dies, the heartbeat stops too.

The phone link lives in real time, so this node uses the monotonic clock of
the computer and not sim time.
"""

import json
import os
from pathlib import Path
import time

from diagnostic_msgs.msg import DiagnosticStatus
from lhr_phone_estop.checker import Checker, Config
from lhr_phone_estop.keys import parse_key_list
from lhr_phone_estop.packets import Car, Mission, U16_UNKNOWN, U8_UNKNOWN
from lhr_phone_estop.udp import open_socket, pump
import rclpy
from rclpy.clock import Clock, ClockType
from rclpy.node import Node
from std_msgs.msg import Bool, String, UInt32

HEARTBEAT = '/lhr/safety/heartbeat'
HEARTBEAT_RAW = '/lhr/safety/heartbeat_raw'
PERIOD_S = 0.02
MS = 1_000_000
# A mission or fault older than this is unknown. A slow simulation still
# reports several times in this real time.
CAR_STALE_NS = 1000 * MS


class PhoneEstop(Node):
    """Run the checker, and stop the car while it does not feed."""

    def __init__(self, clock_ns=time.monotonic_ns):
        super().__init__('phone_estop')
        self._clock_ns = clock_ns
        port = self.declare_parameter('port', 47396).value
        # No real default: #200 picks the age limit. The checker refuses 0.
        max_age_ms = self.declare_parameter('max_age_ms', 0).value
        settle_ms = self.declare_parameter('settle_ms', 2000).value
        key_list = self.declare_parameter('key_list', '').value
        log_path = self.declare_parameter('log_path', '').value
        phones = parse_key_list(Path(key_list).read_text(encoding='ascii'))
        if not phones:
            raise ValueError(f'{key_list} has no phone, so nothing could arm the car')
        self.checker = Checker(phones, Config(max_age_ms, settle_ms), clock_ns(), os.urandom)
        self._log = open(log_path, 'w', encoding='utf-8') if log_path else None

        self._mission = (Mission.UNKNOWN, None)  # value, arrival
        self._fault = (U8_UNKNOWN, None)
        self._orin_ns = None  # the last heartbeat of safety_node
        self._state = None
        self._go_epoch = None  # the Go that was already passed on

        self._heartbeat_pub = self.create_publisher(UInt32, HEARTBEAT, 10)
        self._emergency_pub = self.create_publisher(Bool, '/lhr/mission/emergency', 10)
        self._go_pub = self.create_publisher(Bool, '/lhr/mission/go', 10)
        self.create_subscription(UInt32, HEARTBEAT_RAW, self._heartbeat_cb, 10)
        self.create_subscription(String, '/lhr/mission/status', self._mission_cb, 10)
        self.create_subscription(DiagnosticStatus, '/lhr/safety/status', self._fault_cb, 10)
        self._socket = open_socket(port)
        self.create_timer(PERIOD_S, self._step, clock=Clock(clock_type=ClockType.STEADY_TIME))
        self.get_logger().info(
            f'Phone e-stop on 127.0.0.1:{self._socket.getsockname()[1]} for '
            f'{", ".join(phones)}, age limit {max_age_ms} ms')

    # ------------------------------------------------------------------
    def _mission_cb(self, msg: String):
        mission = Mission.__members__.get(msg.data, Mission.UNKNOWN)
        self._mission = (mission, self._clock_ns())

    def _fault_cb(self, msg: DiagnosticStatus):
        codes = [int(value.value) for value in msg.values if value.key == 'code']
        self._fault = (codes[0] if codes else U8_UNKNOWN, self._clock_ns())

    def _heartbeat_cb(self, msg: UInt32):
        self._orin_ns = self._clock_ns()
        # The checker decides at this moment. An old decision must not feed.
        if self._step().feed:
            self._heartbeat_pub.publish(msg)

    # ------------------------------------------------------------------
    def _step(self):
        """Read the phones, decide, and stop the car or pass a Go on."""
        self.checker.car = self._car(self._clock_ns())
        pump(self._socket, self.checker, self._clock_ns)
        decision = self.checker.poll(self._clock_ns())
        if not decision.feed:
            self._emergency_pub.publish(Bool(data=True))
        if decision.go and decision.epoch != self._go_epoch:
            # Once for each Go. A repeat could start the car by itself at a later READY.
            self._go_epoch = decision.epoch
            self._go_pub.publish(Bool(data=True))
        if decision.state != self._state:
            self._state = decision.state
            self.get_logger().info(f'{decision.state.name} ({decision.reason.name})')
        self._write_log()
        return decision

    def _car(self, now_ns: int) -> Car:
        def fresh(value, unknown):
            reported, arrival_ns = value
            old = arrival_ns is None or now_ns - arrival_ns > CAR_STALE_NS
            return unknown if old else reported

        return Car(
            mission=fresh(self._mission, Mission.UNKNOWN),
            fault=fresh(self._fault, U8_UNKNOWN),
            orin_age_ms=(U16_UNKNOWN if self._orin_ns is None
                         else (now_ns - self._orin_ns) // MS))

    def _write_log(self):
        if self._log:
            self._log.writelines(json.dumps(record) + '\n' for record in self.checker.records)
        self.checker.records.clear()

    def destroy_node(self):
        self._socket.close()
        if self._log:
            self._log.close()
        super().destroy_node()


def main(args=None):
    """Entry point."""
    rclpy.init(args=args)
    node = PhoneEstop()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    node.destroy_node()
    rclpy.try_shutdown()


if __name__ == '__main__':
    main()
