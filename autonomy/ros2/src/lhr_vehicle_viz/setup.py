from setuptools import setup

package_name = 'lhr_vehicle_viz'

setup(
    name=package_name,
    version='0.0.0',
    packages=[package_name],
    data_files=[
        ('share/ament_index/resource_index/packages',
            ['resource/' + package_name]),
        ('share/' + package_name, ['package.xml']),
    ],
    install_requires=['setuptools'],
    zip_safe=True,
    maintainer='gray',
    maintainer_email='gray@todo.todo',
    description='Viewer nodes that draw Orion in Foxglove.',
    license='MIT',
    tests_require=['pytest'],
    entry_points={
        'console_scripts': [
            'vehicle_viz = lhr_vehicle_viz.vehicle_viz_node:main',
            'vehicle_scene = lhr_vehicle_viz.vehicle_scene_node:main',
        ],
    },
)
