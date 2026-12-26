from glob import glob
import os

from setuptools import setup

package_name = 'lhr_phone_estop'

setup(
    name=package_name,
    version='0.0.0',
    packages=[package_name],
    data_files=[
        ('share/ament_index/resource_index/packages',
            ['resource/' + package_name]),
        ('share/' + package_name, ['package.xml']),
        (os.path.join('share', package_name, 'vectors'),
            glob('vectors/*.json')),
    ],
    install_requires=['setuptools'],
    zip_safe=True,
    entry_points={
        'console_scripts': [
            'phone_estop_sender = lhr_phone_estop.sender:main',
        ],
    },
    maintainer='gray',
    maintainer_email='gray@todo.todo',
    description='The phone e-stop messages: packets, the reference checker for BEVO, '
                'fixed test bytes and a test sender.',
    license='MIT',
    tests_require=['pytest'],
)
