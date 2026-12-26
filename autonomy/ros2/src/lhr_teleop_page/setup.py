from glob import glob
import os

from setuptools import setup

package_name = 'lhr_teleop_page'

setup(
    name=package_name,
    version='0.0.0',
    packages=[package_name],
    data_files=[
        ('share/ament_index/resource_index/packages',
            ['resource/' + package_name]),
        ('share/' + package_name, ['package.xml']),
        (os.path.join('share', package_name, 'web'),
            [name for name in glob('web/*') if os.path.isfile(name)]),
        (os.path.join('share', package_name, 'web/fonts'),
            glob('web/fonts/*')),
    ],
    install_requires=['setuptools'],
    zip_safe=True,
    entry_points={
        'console_scripts': [
            'teleop_page = lhr_teleop_page.teleop_page:main',
        ],
    },
    maintainer='gray',
    maintainer_email='gray@todo.todo',
    description='The web page of the remote operator: the picture of the car, and commands '
                'from a wheel and pedals.',
    license='MIT',
    tests_require=['pytest'],
)
