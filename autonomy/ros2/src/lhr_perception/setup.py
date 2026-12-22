from glob import glob

from setuptools import setup

package_name = 'lhr_perception'

setup(
    name=package_name,
    version='0.0.0',
    packages=[package_name],
    data_files=[
        ('share/ament_index/resource_index/packages',
            ['resource/' + package_name]),
        ('share/' + package_name, ['package.xml']),
        ('share/' + package_name + '/launch', glob('launch/*.launch.py')),
    ],
    install_requires=['setuptools'],
    zip_safe=True,
    maintainer='gray',
    maintainer_email='gray@todo.todo',
    description='LiDAR-based cone perception for FSAE driverless.',
    license='TODO: License declaration',
    tests_require=['pytest'],
    entry_points={
        'console_scripts': [
            'camera_lidar_fusion = lhr_perception.camera_lidar_fusion:main',
            'camera_color_classifier = lhr_perception.camera_color_classifier:main',
            'lidar_cone_detector = lhr_perception.lidar_cone_detector:main',
            'evaluate_recordings = lhr_perception.evaluate_recordings:main',
        ],
    },
)
