import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "streampilot"))
from streampilot import server


class ViewerRoleTests(unittest.TestCase):
    def setUp(self):
        self.session = {}
        self.app = server.App()
        self.session_patch = patch.object(server.cherrypy, "session", self.session, create=True)
        self.session_patch.start()
        self.addCleanup(self.session_patch.stop)
        request = patch.object(server.cherrypy.request, 'method', 'GET')
        request.start()
        self.addCleanup(request.stop)

    def login(self, username, password):
        with self.assertRaises(server.cherrypy.HTTPRedirect) as result:
            self.app.login_post(username, password)
        url = urlsplit(result.exception.urls[0])
        return url.path + ("?" + url.query if url.query else "")

    def test_login_roles_and_admin_precedence(self):
        env = {"SP_USER": "admin", "SP_PASSWORD": "admin-pass",
               "SP_VIEWER_USER": "viewer", "SP_VIEWER_PASSWORD": "viewer-pass"}
        with patch.dict(os.environ, env, clear=True):
            self.assertEqual(self.login(" viewer ", "viewer-pass"), "/")
            self.assertEqual(self.session, {"username": "viewer", "role": "viewer"})
            self.assertEqual(self.login("admin", "admin-pass"), "/")
            self.assertEqual(self.session, {"username": "admin", "role": "admin"})
            self.assertEqual(self.login("viewer", "wrong"), "/login?msg=error")
            self.assertEqual(self.session["role"], "admin")
        with patch.dict(os.environ, {"SP_VIEWER_USER": "admin", "SP_VIEWER_PASSWORD": "admin"}, clear=True):
            self.assertEqual(self.login("admin", "admin"), "/")
            self.assertEqual(self.session["role"], "admin")

    def test_viewer_requires_both_environment_variables(self):
        for env in ({}, {"SP_VIEWER_USER": "viewer"},
                    {"SP_VIEWER_PASSWORD": "viewer-pass"},
                    {"SP_VIEWER_USER": "viewer", "SP_VIEWER_PASSWORD": ""}):
            with self.subTest(env=env), patch.dict(os.environ, env, clear=True):
                self.assertEqual(self.login("viewer", "viewer-pass"), "/login?msg=error")
                self.assertNotIn("username", self.session)

    def test_tech_login_requires_distinct_user_and_password(self):
        env = {"SP_USER": "admin", "SP_PASSWORD": "admin-pass",
               "SP_VIEWER_USER": "viewer", "SP_VIEWER_PASSWORD": "viewer-pass",
               "SP_TECH_USER": "tech", "SP_TECH_PASSWORD": "tech-pass"}
        with patch.dict(os.environ, env, clear=True):
            self.assertEqual(self.login("tech", "tech-pass"), "/")
            self.assertEqual(self.session["role"], "tech")
            self.assertEqual(self.login("tech", "wrong"), "/login?msg=error")
        for username in ("admin", "viewer"):
            with self.subTest(username=username), patch.dict(os.environ, {**env, "SP_TECH_USER": username}, clear=True):
                self.assertEqual(self.login(username, "tech-pass"), "/login?msg=error")
        with patch.dict(os.environ, {"SP_TECH_USER": "tech"}, clear=True):
            self.assertEqual(self.login("tech", "tech-pass"), "/login?msg=error")

    def test_session_list_controls_for_viewer_and_admin(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("""CREATE TABLE live_session (
            id INTEGER, device_id TEXT, device_host TEXT, input_key TEXT,
            input_index INTEGER, input_identifier TEXT, input_display_name TEXT,
            started_at TEXT, ended_at TEXT, title TEXT)""")
        db.executemany("INSERT INTO live_session VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", [
            (1, "device", "host", "key", 1, "input", "name", "2026-01-01T00:00:00", None, "live"),
            (2, "device", "host", "key", 1, "input", "name", "2026-01-01T00:00:00", "2026-01-01T01:00:00", "ended"),
        ])
        response = SimpleNamespace(headers={})
        with patch.object(server, "connect_db", return_value=db), \
             patch.object(server.cherrypy, "response", response):
            for role in ("viewer", "tech", "admin", None):
                with self.subTest(role=role):
                    self.session.clear()
                    self.session["username"] = "user"
                    if role:
                        self.session["role"] = role
                    body = self.app.logs_ui().decode()
                    for sid in (1, 2):
                        self.assertIn(f'href="/log_view?session_id={sid}"', body)
                    for path in ("/log_download?", "/log_download_csv?", "/log_download_geojson?"):
                        self.assertEqual(path in body, role != "viewer", path)
                    for path in ('action="/log_stop"', 'action="/log_delete"',
                                 'href="/log_import"', 'action="/log_purge"', 'action="/log_rename"'):
                        self.assertEqual(path in body, role not in ("viewer", "tech"), path)
                    self.assertEqual('href="/log_pdf?session_id=2"' in body, role not in ("viewer", "tech"))
                    self.assertNotIn('href="/log_pdf?session_id=1"', body)
                    self.assertIn('class="local-ts session-start" data-utc="2026-01-01T00:00:00"', body)

    def test_dashboard_management_controls_for_viewer_and_admin(self):
        device = {"id": 1, "name": "Device", "host": "host", "port": 443}
        cases = (
            ("dashboard.html", {"devices": []}, "Add device", "/logs_ui"),
            ("dashboard.html", {"devices": [device]}, "Manage devices", "/logs_ui"),
            ("gateway_dashboard.html", {"srt_gateways": []}, "Manage devices", "/gateway_logs"),
            ("gateway_dashboard.html", {"srt_gateways": [device]}, "Manage devices", "/gateway_logs"),
        )
        for role in ("viewer", "tech", "admin", None):
            self.session.clear()
            if role:
                self.session["role"] = role
            for template, context, button, logs_url in cases:
                with self.subTest(role=role, template=template, context=context):
                    body = server.render(template, page_title="Dashboard", **context).decode()
                    for item in (button, 'href="/devices"', 'href="/settings"'):
                        self.assertEqual(item in body, role not in ("viewer", "tech"), item)
                    self.assertIn(f'href="{logs_url}"', body)

    def test_viewer_cannot_call_admin_handlers_directly(self):
        self.session.update(username='viewer', role='viewer')
        routes = ('devices', 'devices_add', 'devices_delete', 'gateway_add_device',
                  'gateway_delete_device', 'gateway_geoip', 'gateway_geoip_save',
                  'gateway_geoip_delete', 'gateway_data_raw', 'gateway_logs_delete',
                  'gateway_report_create', 'gateway_report_delete', 'health_json',
                  'settings', 'settings_slack_save', 'settings_slack_test',
                  'log_rename', 'log_stop', 'log_delete', 'log_purge', 'log_import',
                  'log_download', 'log_download_csv', 'log_download_geojson')
        with patch.object(server, 'connect_db', side_effect=AssertionError('handler ran')):
            for method in ('GET', 'POST'):
                server.cherrypy.request.method = method
                for route in routes:
                    with self.subTest(method=method, route=route):
                        with self.assertRaises(server.cherrypy.HTTPError) as error:
                            getattr(self.app, route)()
                        self.assertEqual(error.exception.code, 403)
            for route in ('index', 'data', 'gateway_route_stats', 'logs_ui', 'session_samples'):
                with self.subTest(route=route):
                    with self.assertRaises(server.cherrypy.HTTPError) as error:
                        getattr(self.app, route)()
                    self.assertEqual(error.exception.code, 403)
        self.session.update(username='admin', role='admin')
        with patch.object(server, 'connect_db', return_value=sqlite3.connect(':memory:')) as connect:
            self.addCleanup(connect.return_value.close)
            connect.return_value.execute('CREATE TABLE live_session (id INTEGER, title TEXT)')
            connect.return_value.execute("INSERT INTO live_session VALUES (1, 'old')")
            with self.assertRaises(server.cherrypy.HTTPRedirect):
                self.app.log_rename('1', 'new')
            self.assertEqual(connect.return_value.execute('SELECT title FROM live_session').fetchone(), ('new',))

    def test_monitoring_uses_filtered_snapshots_without_device_calls(self):
        self.session.update(username='viewer', role='viewer')
        streamhub = server._viewer_streamhub_snapshot({
            'configuration': {'api_key': 'secret'},
            'inputs': {'0': {'protocol': 'sst', 'status': 'on', 'latitude': 45.0,
                             'links': {'eth': {'rx_bitrate': 250, 'password': 'secret'}}}},
        })
        gateway = server._viewer_gateway_snapshot(
            {'name': 'Route', 'source': {'port': 2000, 'passphrase': 'secret'}},
            {'route': {'source': {'bitrate': 2.5, 'connections': [
                {'srtRoundTripTime': 10, 'token': 'secret'},
            ]}}},
        )
        with (
            patch.object(server.cherrypy, 'response', SimpleNamespace(headers={})),
            patch.object(server, 'POLLER', SimpleNamespace(viewer_snapshots={1: {'ok': True, 'payload': streamhub}})),
            patch.object(server, 'SRT_POLLER', SimpleNamespace(viewer_snapshots={'gateway': {'route': gateway}})),
            patch.object(server, 'connect_db', side_effect=AssertionError('unexpected DB access')),
            patch.object(server, 'fetch_streamhub', side_effect=AssertionError('unexpected device request')),
        ):
            device_data = self.app.data(id='1')
            route_data = self.app.gateway_route_stats(host='gateway', route_id='route')
            self.assertNotIn(b'secret', device_data + route_data)
            self.assertEqual(json.loads(device_data)['payload']['inputs']['0']['links']['eth']['rx_bitrate'], 250)
            self.assertEqual(json.loads(route_data)['stats']['route']['source']['bitrate'], 2.5)
            self.assertFalse(json.loads(self.app.data(id='2'))['ok'])

    def test_viewer_playback_reads_from_read_only_database(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(server, 'DB_PATH', Path(tmp) / 'data.db'):
            logger = server.LiveLogger.__new__(server.LiveLogger)
            logger.db_path = str(server.DB_PATH)
            logger._init_db()
            server._init_db()
            with sqlite3.connect(server.DB_PATH) as db:
                db.execute("INSERT INTO live_session (id,device_id,input_key,input_index,started_at,title) "
                           "VALUES (1,'device','input',1,'2026-01-01T00:00:00','Live')")
                db.execute("INSERT INTO live_sample (session_id,ts,link_name,rx_bitrate) "
                           "VALUES (1,'2026-01-01T00:00:00','eth',300)")
            self.session.update(username='viewer', role='viewer')
            with patch.object(server.cherrypy, 'response', SimpleNamespace(headers={})) as response:
                page = self.app.log_view(session_id='1')
                self.assertIn(b'/session_samples?session_id=', page)
                self.assertNotIn(b'Download JSON', page)
                samples = json.loads(self.app.session_samples('1'))
                self.assertEqual(samples['samples'][0]['links'][0]['rx_bitrate'], 300)
                self.assertNotIn('Content-Disposition', response.headers)
            with server.connect_db() as db:
                with self.assertRaisesRegex(sqlite3.OperationalError, 'readonly'):
                    db.execute('UPDATE live_session SET title = NULL')

    def test_tech_exports_are_read_only_and_viewer_cannot_export(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(server, 'DB_PATH', Path(tmp) / 'data.db'):
            logger = server.LiveLogger.__new__(server.LiveLogger)
            logger.db_path = str(server.DB_PATH)
            logger._init_db()
            server._init_db()
            with sqlite3.connect(server.DB_PATH) as db:
                db.execute("INSERT INTO live_session (id,device_id,input_key,input_index,started_at,title) "
                           "VALUES (1,'device','input',1,'2026-01-01T00:00:00','Live')")
                db.execute("INSERT INTO live_sample (session_id,ts,latitude,longitude,link_name,rx_bitrate) "
                           "VALUES (1,'2026-01-01T00:00:00',40,-73,'eth',300)")
            self.session.update(username='tech', role='tech')
            with patch.object(server.cherrypy, 'response', SimpleNamespace(headers={})):
                self.assertEqual(json.loads(self.app.log_download('1'))['session']['id'], 1)
                self.assertIn('ts_utc', self.app.log_download_csv('1').decode())
                self.assertEqual(json.loads(self.app.log_download_geojson('1'))['type'], 'FeatureCollection')
                for route in ('devices', 'settings', 'log_delete', 'log_rename'):
                    with self.subTest(route=route):
                        with self.assertRaises(server.cherrypy.HTTPError) as error:
                            getattr(self.app, route)()
                        self.assertEqual(error.exception.code, 403)
                server.cherrypy.request.method = 'POST'
                for route in ('log_download', 'log_download_csv', 'log_download_geojson'):
                    with self.subTest(route=route):
                        with self.assertRaises(server.cherrypy.HTTPError) as error:
                            getattr(self.app, route)('1')
                        self.assertEqual(error.exception.code, 403)
                server.cherrypy.request.method = 'GET'
                self.session.update(username='viewer', role='viewer')
                for route in ('log_download', 'log_download_csv', 'log_download_geojson'):
                    with self.subTest(route=route):
                        with self.assertRaises(server.cherrypy.HTTPError) as error:
                            getattr(self.app, route)('1')
                        self.assertEqual(error.exception.code, 403)

if __name__ == "__main__":
    unittest.main()
