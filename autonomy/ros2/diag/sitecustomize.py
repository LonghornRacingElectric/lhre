import os, time
if os.environ.get('PUBLOG'):
    try:
        import rclpy.publisher as p
        real = p.Publisher.publish
        T0 = time.time()
        def publish(self, m):
            a = time.time(); real(self, m); b = time.time()
            if b - a > 0.02:
                with open(os.environ['PUBLOG'], 'a') as f:
                    f.write(f'  SLOW pub {self.topic_name} pid {os.getpid()} at {a - T0:.2f} took {b - a:.3f}\n')
        p.Publisher.publish = publish
    except ImportError:
        pass
