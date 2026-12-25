from setuptools import setup

package_name = 'lhr_stress'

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
    maintainer='LHR',
    maintainer_email='autonomy@lhre.org',
    description='Random courses with random sensor faults, in a closed loop.',
    license='MIT',
    tests_require=['pytest'],
    entry_points={
        'console_scripts': [
            'stress = lhr_stress.__main__:main',
        ],
    },
)
