"""Exercise the existing-database upgrade in a private PostgreSQL cluster."""

import os
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from generate_schema import parse_sql_schema


INGEST = Path(__file__).resolve().parents[1] / 'stack' / 'ingest'
TEMPERATURES = [f'tire_temp_{corner}_{phase}_c'
                for phase in ('pre', 'post') for corner in ('fl', 'fr', 'rl', 'rr')]


class TireSetMigrationTest(unittest.TestCase):
    def test_upgrade_and_fresh_schema(self):
        for binary in ('initdb', 'pg_ctl', 'psql'):
            self.assertIsNotNone(shutil.which(binary), f'{binary} must be on PATH')
        with tempfile.TemporaryDirectory(prefix='lhre-tires-') as directory:
            data = str(Path(directory) / 'data')
            env = {**{k: v for k, v in os.environ.items() if not k.startswith('PG')}, 'PGHOST': directory, 'PGPORT': '5432',
                   'PGUSER': 'postgres', 'PGDATABASE': 'postgres',
                   'PGSERVICEFILE': '/dev/null', 'PGPASSFILE': directory + '/no-password-file'}

            def run(*args, sql=None, check=True):
                result = subprocess.run(args, input=sql, text=True, capture_output=True,
                                        env=env)
                if check and result.returncode:
                    self.fail(f"{args[0]} failed: {result.stdout}\n{result.stderr}")
                return result

            def query(sql, database='upgrade', check=True):
                result = run('psql', '-X', '-v', 'ON_ERROR_STOP=1', '-At',
                             '-d', database, sql=sql, check=check)
                return result

            run('initdb', '-D', data, '-U', 'postgres', '-A', 'trust', '--no-locale')
            # A private Unix socket avoids both live credentials and TCP listeners.
            run('pg_ctl', '-D', data, '-l', str(Path(directory) / 'server.log'),
                '-o', f"-k {directory} -h ''", '-w', 'start')
            try:
                query('CREATE ROLE electric; CREATE DATABASE upgrade; CREATE DATABASE fresh;',
                      database='postgres')
                common = (INGEST / 'common_schema.sql').read_text()
                query(common)
                # Restore the preceding schema, then seed representative old runs.
                query('ALTER TABLE drive_day DROP CONSTRAINT drive_day_tire_set_fk; '
                      'ALTER TABLE drive_day DROP COLUMN tire_set_id, ' +
                      ', '.join('DROP COLUMN ' + column for column in TEMPERATURES) +
                      '; DROP TABLE tire_set; '
                      "INSERT INTO drive_day(date, track_name, packet_start, packet_end) "
                      "VALUES ('2026-10-01', 'Legacy run', 100, 200);")
                before = query('SELECT row_to_json(d) FROM drive_day d;').stdout.strip()
                query((INGEST / 'tire_set_migration.sql').read_text())
                old = query('SELECT row_to_json(d)::jsonb - ARRAY[' +
                            ','.join("'" + name + "'" for name in ['tire_set_id'] + TEMPERATURES) +
                            '] FROM drive_day d;').stdout.strip()
                self.assertEqual(json.loads(before), json.loads(old))
                self.assertEqual(query('SELECT count(*) FROM drive_day WHERE ' +
                                       ' AND '.join(name + ' IS NULL' for name in
                                                    ['tire_set_id'] + TEMPERATURES)).stdout.strip(), '1')
                query("INSERT INTO tire_set(code) VALUES ('TRACK-01'); "
                      'UPDATE drive_day SET tire_set_id=1, tire_temp_fl_pre_c=25, '
                      'tire_temp_rr_post_c=55 WHERE day_id=1;')
                self.assertEqual(query('SELECT t.code, d.tire_temp_fl_pre_c, '
                                       'd.tire_temp_rr_post_c FROM drive_day d '
                                       'JOIN tire_set t USING(tire_set_id);').stdout.strip(),
                                 'TRACK-01|25|55')
                for sql, state in [
                    ('UPDATE drive_day SET tire_set_id=32767;', ('23503',)),
                    ('DELETE FROM tire_set WHERE tire_set_id=1;', ('23001', '23503')),
                    ("INSERT INTO tire_set(code) VALUES ('TRACK-01');", ('23505',)),
                ]:
                    result = query('\\set VERBOSITY verbose\n' + sql, check=False)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertTrue(any(code in result.stderr for code in state), result.stderr)
                self.assertEqual(query('SELECT retired FROM tire_set;').stdout.strip(), 'f')
                query("INSERT INTO drive_day(date) VALUES ('2026-10-02');")
                self.assertEqual(query('SELECT count(*) FROM drive_day;').stdout.strip(), '2')
                query((INGEST / 'orion_db_init.sql').read_text(), database='fresh')
                # ALTER TABLE appends columns; compare definitions by name.
                def signature(database):
                    return query("""SELECT table_name, column_name, data_type, is_nullable,
                        coalesce(column_default, '') FROM information_schema.columns
                        WHERE table_schema='public' AND table_name IN ('tire_set','drive_day')
                        ORDER BY table_name, column_name;""", database).stdout
                self.assertEqual(signature('upgrade'), signature('fresh'))
                for table in parse_sql_schema(common):
                    if table['name'] in ('tire_set', 'drive_day'):
                        actual = query("SELECT column_name FROM information_schema.columns "
                                       "WHERE table_schema='public' AND table_name='" +
                                       table['name'] + "' ORDER BY column_name;", 'fresh').stdout.splitlines()
                        self.assertEqual(sorted(c['name'] for c in table['columns']), actual)
                def constraints(database):
                    return query("""SELECT conrelid::regclass, conname, pg_get_constraintdef(oid)
                        FROM pg_constraint WHERE conrelid IN
                        ('public.tire_set'::regclass, 'public.drive_day'::regclass)
                        ORDER BY conrelid::regclass::text, conname;""", database).stdout
                self.assertEqual(constraints('upgrade'), constraints('fresh'))
                def indexes(database):
                    return query("SELECT indexdef FROM pg_indexes WHERE schemaname='public' "
                                 "AND indexname='drive_day_tire_set_id_idx';", database).stdout
                self.assertEqual(indexes('upgrade'), indexes('fresh'))
                self.assertTrue(indexes('upgrade').strip())
                result = query((INGEST / 'tire_set_migration.sql').read_text(), check=False)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(query('SELECT count(*) FROM drive_day;').stdout.strip(), '2')
            finally:
                run('pg_ctl', '-D', data, '-m', 'fast', '-w', 'stop')


if __name__ == '__main__':
    unittest.main()
