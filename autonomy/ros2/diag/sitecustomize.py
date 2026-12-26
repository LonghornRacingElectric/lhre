import os, time
if os.environ.get('PUBLOG'):
    try:
        import rclpy.publisher as p
        real, last = p.Publisher.publish, {}
        def publish(self, m):
            a = time.monotonic(); real(self, m); b = time.monotonic()
            t = self.topic_name; gap = a - last.get(t, a); last[t] = b
            if b - a > 0.03 or (gap > 0.15 and t in ('/lhr/imu/data', '/lhr/vehicle/odom_truth', '/lhr/sensor/wheel_speeds', '/lhr/lidar/points', '/lhr/vehicle/steering_measured')):
                with open(os.environ['PUBLOG'], 'a') as f:
                    f.write(f'PUB {t} pid {os.getpid()} mono {a:.3f} took {b - a:.3f} idle before {gap:.3f}\n')
        p.Publisher.publish = publish
    except ImportError:
        pass
