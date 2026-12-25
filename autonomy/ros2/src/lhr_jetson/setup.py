from glob import glob
import os

from setuptools import setup

package_name = 'lhr_jetson'

setup(
    name=package_name,
    version='0.0.0',
    packages=[package_name],
    data_files=[
        ('share/ament_index/resource_index/packages',
            ['resource/' + package_name]),
        ('share/' + package_name, ['package.xml']),
        (os.path.join('share', package_name, 'systemd'),
            glob('systemd/*.service')),
        (os.path.join('share', package_name, 'config'),
            glob('config/*.env')),
        (os.path.join('share', package_name, 'launch'),
            glob('launch/*.launch.py')),
    ],
    install_requires=['setuptools'],
    zip_safe=True,
    entry_points={
        'console_scripts': [
            'jetperf = lhr_jetson.jetperf:main',
            'shm_clean = lhr_jetson.shm_clean:main',
        ],
    },
    maintainer='gray',
    maintainer_email='gray@todo.todo',
    description='The Jetson car computer: car.launch.py starts the driverless '
                'stack, jetperf pins the clocks only while a run or a mission '
                'needs them, and car_base keeps other computers out of its '
                'ROS network.',
    license='MIT',
    tests_require=['pytest'],
)
