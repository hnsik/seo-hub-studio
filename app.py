from argparse import ArgumentParser
from datetime import UTC, datetime
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
from local_http import content_type, discard_rejected_body
import os
from pathlib import Path
import re
from shutil import copyfileobj
from sqlite3 import Error as SQLiteError
from tempfile import TemporaryDirectory, TemporaryFile
import threading
from urllib.parse import parse_qs
from urllib.parse import urlsplit
import webbrowser

from backup import LIMIT, MEDIA_LIMIT, make_backup, prepare_media, restore_backup, write_asset
from block_markup import code_fragment
import animations
import backgrounds
import google_fonts
from demo import clean_demo
from favicons import clean_vector, vector_svg
from site_fonts import FONT_FILE, FONT_LIMIT, MIME as FONT_MIME, compress_woff2, inspect_font
from icons import icon_catalog
from importer import MAX_BYTES as IMPORT_LIMIT, import_file, import_url
from pages import change_page
from page_code import FIELDS as CODE_FIELDS, code_fields, css_error
from block_catalog import FIXED_ORDER_TYPES, MAX_CONTAINER_DEPTH, editor_catalog
from presets import TYPES, block, default_body, presets
from render import WEB, asset_path, audit, export, mobile_audit, mobile_performance, page_data, render
from site_audit import check_site
from storage import Conflict, Store, clean
import ai_content
import api_spend
from provider_errors import QuotaExhausted
import ai_images
import design_reconstruction
import design_assistant
import theme_studio
import site_wizard
import studio_agent
import analytics
import experiments
import experiment_sites
import cannibalization
import traffic_analytics
import traffic_segments
import cloudflare_pages
import cloudflare_production
import github_pages
import github_sync
import access_gateway
import sftp_publish
import connection_diagnostics
import competitors
import competitor_studies
import competitor_paths
import reference_analysis
import competitor_evidence
import site_health
import health_scheduler
import telegram_events
import telegram_notifications
import desktop_updates
import indexing
import index_diagnostics
import performance_audit
import seo_report
import editorial
import duplicate_content
import content_refresh
import deployment_checks
import domain_expiration
import domain_finder
import domain_archive
import domain_evidence
import dns_diagnostics
import dns_manager
import internal_links
import link_checks
import resource_integrity
import game_discovery
import game_trend_updates
import game_monitor
import games
import profile_archive
import profile_schedule
import media_library
import import_capture
import import_queue
import site_screenshots
import mobile_load
import image_processing
import video_processing
import mcp_proposals
import keywords
import search_intent
import compliance
import research_xlsx
import cluster_plans
import keyword_research
import publishing
import scheduled_publish
import vercel_rollbacks
import research
import research_providers
import trends
import finance
import activity
import auto_responsive
import batch_publish
import bulk_styles
import bulk_updates
import site_center
import site_dashboard
import site_migration
import rank_tracker
import serp_archive
import backlinks
import components
import themes
import user_templates
import link_manager

def preview_version(value):
    if not value.isascii() or not value.isdecimal() or len(value) > 18 or int(value) < 1:
        raise ValueError('Недопустимая версия проекта.')
    return int(value)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, payload, content_type, status=200, download=None, preview=False, code_lab=False,
              edit_preview=False, preview_resources='/', transfer=None, original_bytes=None, capture=False,
              file_size=None):
        if transfer and not transfer.wait_for_headers():
            self.close_connection = True
            return
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(payload) if file_size is None else file_size))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        if content_type in FONT_MIME.values() and self.headers.get('Origin') == 'null':
            self.send_header('Access-Control-Allow-Origin', 'null')
            self.send_header('Vary', 'Origin')
        origin = f'http://127.0.0.1:{self.server.server_port}'
        if capture:
            policy = import_capture.CAPTURE_POLICY
        elif code_lab:
            policy = (f"default-src 'none'; script-src {origin}/code-lab.js 'unsafe-eval'; "
                      "style-src 'unsafe-inline'; img-src data:; form-action 'none'; base-uri 'none'; "
                      "frame-ancestors 'self'; sandbox allow-scripts")
        elif preview:
            script_sources = ' '.join(origin + preview_resources + name for name in ('site-order.js', 'site-motion.js'))
            if edit_preview:
                script_sources += f' {origin}/preview-edit.js'
            policy = (f"default-src 'none'; script-src {script_sources}; style-src 'self' 'unsafe-inline'; "
                      "img-src 'self'; media-src 'self'; font-src 'self'; frame-src 'self'; form-action 'none'; base-uri 'none'; frame-ancestors 'self'")
            if edit_preview:
                policy += '; sandbox allow-scripts'
        elif content_type == 'image/svg+xml':
            policy = "default-src 'none'; frame-ancestors 'none'; sandbox"
        else:
            policy = ("default-src 'self'; img-src 'self' blob:; frame-src 'self' blob:; style-src 'self' 'unsafe-inline'; "
                      "media-src 'self' blob:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
        self.send_header('Content-Security-Policy', policy)
        if download:
            self.send_header('Content-Disposition', f'attachment; filename="{download}"')
        if original_bytes is not None:
            self.send_header('X-Studio-Original-Bytes', str(original_bytes))
        try:
            self.end_headers()
            if transfer:
                transfer.write(payload, self.wfile)
            elif file_size is not None:
                copyfileobj(payload, self.wfile, profile_archive.CHUNK)
            else:
                self.wfile.write(payload)
        except (ConnectionError, TimeoutError):
            # A replaced or closed preview can cancel requests on any platform.
            self.close_connection = True

    def json(self, data, status=200):
        self.reply(json.dumps(data, ensure_ascii=False).encode(), 'application/json', status)

    def read(self, limit):
        size = int(self.headers.get('Content-Length', '0'))
        if size < 1 or size > limit:
            raise ValueError('Недопустимый размер запроса.')
        self.connection.settimeout(12)
        data = self.rfile.read(size)
        if len(data) != size:
            raise ValueError('Запрос получен не полностью.')
        return data

    def save_profile_upload(self, stream):
        remaining = int(self.headers.get('Content-Length', '0'))
        if not 0 < remaining <= profile_archive.ARCHIVE_LIMIT:
            raise ValueError('Выберите ZIP профиля Studio размером до 4 ГиБ данных.')
        self.connection.settimeout(30)
        while remaining:
            block = self.rfile.read(min(remaining, profile_archive.CHUNK))
            if not block:
                raise ValueError('Архив получен не полностью.')
            stream.write(block)
            remaining -= len(block)

    def profile_download(self, archive, filename):
        with archive.open('rb') as stream:
            return self.reply(stream, 'application/zip', download=filename, file_size=os.fstat(stream.fileno()).st_size)

    def profile_zip(self, operation, name=None):
        if not self.server.profile_archive_lock.acquire(timeout=1):
            raise Conflict('Дождитесь завершения текущей операции с профилем.')
        try:
            root = self.server.store.root
            if operation == 'backup':
                with TemporaryDirectory(dir=root) as temporary:
                    archive = Path(temporary) / 'profile.zip'
                    profile_archive.write_archive(root, archive)
                    return self.profile_download(archive, 'SEOHubStudio-profile.zip')
            if operation == 'upload':
                restored = profile_archive.stage_restore(root, self.save_profile_upload)
            else:
                archive = profile_schedule.backup_path(root, name)
                if operation == 'download':
                    return self.profile_download(archive, archive.name)
                restored = profile_archive.restore_archive(root, archive)
            return self.json(dict(id=restored.name, path=str(restored), can_open=self.server.open_profile is not None))
        finally:
            self.server.profile_archive_lock.release()

    def file(self, path, transfer=None):
        if not path or not path.is_file():
            raise KeyError('Файл не найден.')
        self.reply(path.read_bytes(), content_type(path), transfer=transfer)

    def do_GET(self):
        self.dispatch(False)

    def do_POST(self):
        self.dispatch(True)

    def dispatch(self, write):
        host = f'127.0.0.1:{self.server.server_port}'
        if self.headers.get_all('Host') != [host]:
            discard_rejected_body(self)
            self.json({'error': 'Недопустимый адрес.'}, 403)
            return
        origin = 'http://' + host
        if write and (self.headers.get_all('Origin') != [origin] or self.headers.get_all('X-Studio') != ['1']):
            discard_rejected_body(self)
            self.json({'error': 'Запрос отклонён.'}, 403)
            return
        try:
            target = urlsplit(self.path)
            self.route(target.path, write, parse_qs(target.query, keep_blank_values=True))
        except Conflict as exc:
            self.json({'error': str(exc)}, 409)
        except KeyError as exc:
            self.json({'error': exc.args[0]}, 404)
        except QuotaExhausted as exc:
            try:
                with self.server.store.connect() as db:
                    db.execute('BEGIN IMMEDIATE')
                    if telegram_events.enabled(db, 'quota'):
                        observed = datetime.now(UTC).date().isoformat()
                        telegram_events.observe(db, 'quota', (exc.provider,), observed)
            except SQLiteError:
                logging.getLogger(__name__).error('Could not queue quota notification')
            self.json({'error': str(exc)}, 400)
        except (ValueError, TypeError, TimeoutError) as exc:
            self.json({'error': str(exc)}, 400)
        except OSError:
            self.json({'error': 'Ошибка доступа к локальному файлу.'}, 500)

    def route(self, path, write, query):
        store = self.server.store
        directory = store.assets
        catalog = self.server.catalog
        if not write:
            if path == '/api/profile/schedule':
                return self.json(self.server.profile_scheduler.status())
            if path == '/api/import-queue':
                with store.connect() as db:
                    return self.json(import_queue.jobs(db))
            if path == '/api/updates/status':
                return self.json(self.server.updates.status())
            if path == '/api/telegram/settings':
                return self.json(self.server.telegram.settings())
            if path == '/api/telegram/history':
                return self.json(self.server.telegram.history())
            if path == '/api/connection-diagnostics/options':
                return self.json(connection_diagnostics.TARGETS)
            if path.startswith('/api/connection-diagnostics/history/'):
                ident = path.removeprefix('/api/connection-diagnostics/history/')
                store.get(ident)
                with store.connect() as db:
                    return self.json(connection_diagnostics.history(db, ident))
            if path == '/api/user-templates':
                with store.connect() as db:
                    return self.json(user_templates.listing(db))
            if path.startswith('/api/style-backup/'):
                with store.connect() as db:
                    payload = bulk_styles.read_backup(db, path.removeprefix('/api/style-backup/'))
                return self.reply(payload, 'application/zip', download='style-update-backup.zip')
            if path == '/api/user-templates/export':
                with store.connect() as db:
                    payload = user_templates.export_library(db, directory)
                return self.reply(payload, 'application/zip', download='studio-template-library.zip')
            if path.startswith('/preset-preview/'):
                index = int(path.removeprefix('/preset-preview/'))
                if not 0 <= index < len(catalog):
                    raise KeyError('Шаблон не найден.')
                html, _ = render(catalog[index], directory, preview=True, slug=query.get('page', [''])[0])
                return self.reply(html.encode(), 'text/html; charset=utf-8', preview=True)
            if path.startswith('/template-preview/'):
                ident = path.removeprefix('/template-preview/')
                with store.connect() as db:
                    snapshot = user_templates.snapshot(db, ident)
                html, _ = render(snapshot, directory, preview=True, slug=query.get('page', [''])[0])
                return self.reply(html.encode(), 'text/html; charset=utf-8', preview=True)
            if path == '/api/palettes':
                with store.connect() as db:
                    return self.json(themes.list_palettes(db))
            if path == '/api/animations':
                with store.connect() as db:
                    return self.json(animations.list_presets(db))
            if path == '/api/components':
                with store.connect() as db:
                    return self.json(components.listing(db, single_only=query.get('single', [''])[0] == '1'))
            if path.startswith('/api/competitors/image/'):
                project = store.get(query.get('id', [''])[0])
                with store.connect() as db:
                    png = competitor_evidence.image(db, project['id'], path.removeprefix('/api/competitors/image/'))
                return self.reply(png, 'image/png')
            if path.startswith('/api/serp-archive/image/'):
                project = store.get(query.get('id', [''])[0])
                ident = path.removeprefix('/api/serp-archive/image/')
                with store.connect() as db:
                    image, content_type = serp_archive.screenshot(db, project['id'], ident)
                return self.reply(image, content_type)
            if path.startswith('/api/indexing/'):
                ident = path.removeprefix('/api/indexing/')
                store.get(ident)
                with store.connect() as db:
                    return self.json(indexing.history(db, ident))
            if path.startswith('/api/site-health/schedule/'):
                ident = path.removeprefix('/api/site-health/schedule/')
                store.get(ident)
                with store.connect() as db:
                    return self.json(health_scheduler.get(db, ident))
            if path == '/api/site-health/notifications':
                with store.connect() as db:
                    return self.json(site_health.certificate_notifications(db))
            if path == '/api/domain-registration/reminders':
                with store.connect() as db:
                    return self.json(domain_expiration.reminders(db))
            if path.startswith('/api/dns/history/'):
                ident = path.removeprefix('/api/dns/history/')
                store.get(ident)
                with store.connect() as db:
                    return self.json(dns_manager.history(db, ident))
            if path.startswith('/api/site-migration/bundle/'):
                project, ident = path.removeprefix('/api/site-migration/bundle/').split('/')
                store.get(project)
                with store.connect() as db:
                    bundle = site_migration.get_row(db, project, ident, include_bundle=True)['bundle']
                return self.reply(bundle, 'application/zip', download='seo-studio-migration.zip')
            if path.startswith('/api/site-migration/history/'):
                project = path.removeprefix('/api/site-migration/history/')
                store.get(project)
                with store.connect() as db:
                    return self.json(site_migration.plan_history(db, project))
            if path.startswith('/api/domain-registration/'):
                ident = path.removeprefix('/api/domain-registration/')
                store.get(ident)
                with store.connect() as db:
                    return self.json(domain_expiration.records(db, ident))
            if path.startswith('/api/site-health/'):
                ident = path.removeprefix('/api/site-health/')
                store.get(ident)
                with store.connect() as db:
                    return self.json(site_health.history(db, ident))
            if path == '/api/games':
                options = {name: query.get(name, [''])[0] for name in ('developer', 'category', 'scope')}
                with store.connect() as db:
                    return self.json(games.listing(db, query.get('query', [''])[0],
                                                   int(query.get('offset', ['0'])[0]), **options))
            if path == '/api/games/discover':
                with store.connect() as db:
                    return self.json(game_discovery.inbox(db, query.get('scope', ['new'])[0],
                                                          query.get('feed', [''])[0], int(query.get('offset', ['0'])[0])))
            if path == '/api/games/unread':
                with store.connect() as db:
                    return self.json({'new': game_discovery.unread_count(db), 'trends': game_trend_updates.unread_count(db)})
            if path == '/api/games/trend-alerts':
                with store.connect() as db:
                    return self.json(game_trend_updates.alerts(db))
            if path == '/api/games/trends':
                with store.connect() as db:
                    return self.json(game_monitor.report(db, query.get('game', [''])[0],
                                                         int(query.get('offset', ['0'])[0])))
            if path == '/api/games/export':
                with store.connect() as db:
                    return self.reply(games.export_csv(db), 'text/csv; charset=utf-8', download='games.csv')
            if path.startswith('/api/cloudflare/history/'):
                ident = path.removeprefix('/api/cloudflare/history/')
                store.get(ident)
                with store.connect() as db:
                    return self.json(cloudflare_pages.history(db, ident))
            if path.startswith('/api/cloudflare/production/history/'):
                ident = path.removeprefix('/api/cloudflare/production/history/')
                with store.connect() as db:
                    return self.json(cloudflare_production.history(db, ident))
            if path.startswith('/api/github-pages/history/'):
                ident = path.removeprefix('/api/github-pages/history/')
                store.get(ident)
                with store.connect() as db:
                    return self.json(github_pages.history(db, ident))
            if path.startswith('/api/sftp/history/'):
                ident = path.removeprefix('/api/sftp/history/')
                store.get(ident)
                with store.connect() as db:
                    return self.json(sftp_publish.history(db, ident))
            if path.startswith('/api/media-library/thumbnail/'):
                name = path.removeprefix('/api/media-library/thumbnail/')
                return self.reply(image_processing.thumbnail(name, directory), 'image/webp')
            if path == '/api/media-library/usage':
                with store.connect() as db:
                    return self.json(media_library.usage(db, query.get('file', [''])[0],
                                                         int(query.get('offset', ['0'])[0])))
            if path.startswith('/api/media-library/'):
                ident = path.removeprefix('/api/media-library/')
                export_csv = query.get('export') == ['csv']
                with store.connect() as db:
                    db.execute('BEGIN')
                    project = store.get_in_transaction(db, ident)
                    if export_csv:
                        result = media_library.project_csv(db, project, directory)
                    else:
                        result = media_library.catalog(db, project, directory, query.get('query', [''])[0],
                                                       query.get('scope', ['all'])[0], int(query.get('offset', ['0'])[0]))
                if export_csv:
                    return self.reply(result, 'text/csv; charset=utf-8', download='project-media.csv')
                return self.json(result)
            if path == '/api/mcp/view':
                html = mcp_proposals.preview(store, query.get('id', [''])[0], query.get('proposal', [''])[0])
                return self.reply(html.encode(), 'text/html; charset=utf-8', preview=True)
            if path.startswith('/api/mcp/proposals/'):
                ident = path.removeprefix('/api/mcp/proposals/')
                store.get(ident)
                with store.connect() as db:
                    return self.json(mcp_proposals.list_proposals(db, ident))
            if path.startswith('/api/ai/drafts/'):
                ident = path.removeprefix('/api/ai/drafts/')
                store.get(ident)
                with store.connect() as db:
                    return self.json(ai_content.drafts(db, ident))
            if path == '/api/ai/images/preview':
                project = store.get(query.get('project', [''])[0])
                _, raw, content_type = self.server.ai_image_drafts.get(project['id'], query.get('draft', [''])[0])
                return self.reply(raw, content_type)
            if path.startswith('/api/analytics/'):
                ident = path.removeprefix('/api/analytics/')
                store.get(ident)
                with store.connect() as db:
                    return self.json(analytics.saved_reports(db, ident))
            if path.startswith('/api/publications/'):
                ident = path.removeprefix('/api/publications/')
                with store.connect() as db:
                    return self.json(publishing.list_deployments(db, ident))
            if path == '/api/research/source-options':
                return self.json(research_providers.source_options())
            if path == '/api/research':
                with store.connect() as db:
                    return self.json(research.list_datasets(db))
            if path in {'/', '/editor.css', '/editor.js', '/custom-code.js', '/code-lab.js', '/research.js', '/publishing.js', '/vercel-rollbacks.js', '/deployment-checks.js', '/scheduled-publish.js', '/analytics.js', '/traffic-segments.js', '/experiments.js', '/compliance.js', '/ai-content.js', '/mcp-editor.js', '/cloudflare.js', '/github-pages.js', '/sftp-publish.js', '/media-library.js', '/games.js', '/competitors.js', '/internal-links.js', '/editorial.js', '/site-health.js', '/telegram-notifications.js', '/desktop-updates.js', '/connection-diagnostics.js', '/domain-registration.js', '/dns.js', '/domain-finder.js', '/indexing.js', '/performance-audit.js', '/seo-report.js', '/finance.js', '/api-spend.js', '/link-manager.js', '/link-library.js', '/link-checks.js', '/site.css', '/site-order.js', '/visual-comparison.js', '/rank-tracker.js', '/cluster-plans.js', '/serp-archive.js', '/backlinks.js', '/project-activity.js', '/bulk-styles.js', '/site-center.js', '/hosting-comparison.js', '/batch-publish.js', '/site-dashboard.js', '/site-migration.js'}:
                return self.file(WEB / ('index.html' if path == '/' else path[1:]))
            if path in {'/preview-edit.js', '/preview-edit.css', '/site-motion.js', '/ai-images.js', '/research-sources.js',
                        '/site-wizard.js', '/studio-agent.js', '/github-sync.js', '/access-control.js', '/theme-studio.js', '/design-assistant.js', '/auto-responsive.js', '/mobile-audit.js', '/mobile-performance.js', '/mobile-video.js',
                        '/import-capture.js', '/import-measurements.js', '/import-queue.js', '/game-discovery.js',
                        '/profile-archive.js'}:
                return self.file(WEB / path[1:])
            if path.startswith('/assets/'):
                return self.file(asset_path(path.removeprefix('/assets/'), directory))
            if path == '/api/library':
                return self.json(dict(projects=store.list(), templates=[p['name'] for p in catalog],
                                      types=TYPES, variants=editor_catalog(), fixedOrderTypes=sorted(FIXED_ORDER_TYPES),
                                      maxContainerDepth=MAX_CONTAINER_DEPTH, icons=icon_catalog(),
                                      animations=animations.catalog(), backgrounds=backgrounds.catalog(),
                                      googleFonts=google_fonts.catalog(), imageProcessing=image_processing.catalog(),
                                      videoProcessing=video_processing.catalog(), aiImages=ai_images.catalog()))
            if path == '/code-lab':
                return self.reply((WEB / 'code-lab.html').read_bytes(), 'text/html; charset=utf-8', code_lab=True)
            if path.startswith('/import-capture/'):
                capture = self.server.import_captures.get(path.removeprefix('/import-capture/'))
                return self.reply(capture.document, 'text/html; charset=utf-8', capture=True)
            if path.startswith('/design-reconstruction/'):
                project = self.server.design_drafts.get(path.removeprefix('/design-reconstruction/'))
                html, _ = render(project, directory, preview=True)
                return self.reply(html.encode(), 'text/html; charset=utf-8', preview=True)
            if path == '/api/page-source':
                project = store.get(query.get('id', [''])[0])
                html, _ = render(project, directory, slug=query.get('page', [''])[0])
                return self.json({'html': html})
            if path == '/api/agent':
                with store.connect() as db:
                    return self.json(dict(read=studio_agent.READ, write=studio_agent.WRITE,
                                          states=studio_agent.STATES, history=studio_agent.history(db),
                                          datasets=research.list_datasets(db), templates=user_templates.listing(db)))
            if path == '/api/agent/view':
                html = studio_agent.preview(store, query.get('id', [''])[0], query.get('project', [''])[0])
                return self.reply(html.encode(), 'text/html; charset=utf-8', preview=True)
            if path == '/api/wizard':
                with store.connect() as db:
                    return self.json(dict(site_wizard.catalog(), drafts=site_wizard.drafts(db)))
            if path == '/api/wizard/view':
                html = site_wizard.preview(store, query.get('id', [''])[0], query.get('page', [''])[0])
                return self.reply(html.encode(), 'text/html; charset=utf-8', preview=True)
            if path == '/api/themes/presets':
                with store.connect() as db:
                    return self.json(theme_studio.presets(db))
            if path == '/api/themes/view':
                reference = dict(id=query.get('id', [''])[0], revision=preview_version(query.get('revision', [''])[0]))
                try:
                    theme = json.loads(query.get('theme', [''])[0])
                except (ValueError, RecursionError) as exc:
                    raise ValueError('Некорректное описание темы.') from exc
                _, candidate = theme_studio.preview(store, dict(theme=theme, projects=[reference]))[0]
                html, _ = render(candidate, directory, preview=True)
                return self.reply(html.encode(), 'text/html; charset=utf-8', preview=True)
            if path == '/api/design-assistant/view':
                proposal = self.server.design_edits.get(query.get('draft', [''])[0])
                slug = query.get('page', [''])[0]
                if slug not in proposal['pages']:
                    raise KeyError('Страница не входит в план изменений.')
                html, _ = render(proposal['candidate'], directory, preview=True, slug=slug)
                return self.reply(html.encode(), 'text/html; charset=utf-8', preview=True)
            if path == '/api/auto-responsive/view':
                requested = dict(id=query.get('id', [''])[0], page=query.get('page', [''])[0],
                                 revision=preview_version(query.get('revision', [''])[0]),
                                 groups=query.get('groups', [''])[0].split(',') if query.get('groups', [''])[0] else [])
                project, slug, _ = auto_responsive.proposed_project(store, requested)
                html, _ = render(clean(project), directory, preview=True, slug=slug)
                return self.reply(html.encode(), 'text/html; charset=utf-8', preview=True)
            if path.startswith('/mobile-load/'):
                token, _, name = path.removeprefix('/mobile-load/').partition('/')
                transfer, html, assets = self.server.mobile_loads.get(token)
                if not name:
                    return self.reply(html, 'text/html; charset=utf-8', preview=True,
                                      preview_resources=f'/mobile-load/{token}/', transfer=transfer)
                if name in {'site.css', 'site-order.js', 'site-motion.js'}:
                    return self.file(WEB / name, transfer)
                if name.startswith('assets/'):
                    return self.file(assets.get(name.removeprefix('assets/')), transfer)
                raise KeyError('Файл не найден.')
            if path.startswith('/preview/'):
                ident = path.removeprefix('/preview/')
                version = preview_version(query['version'][0]) if 'version' in query else None
                project = store.get(ident) if version is None else store.snapshot(ident, version, include_current=True)
                channel = query.get('edit', [''])[0]
                channel = channel if version is None and re.fullmatch(r'[a-f0-9]{32}', channel) else ''
                html, _ = render(project, directory, preview=True, slug=query.get('page', [''])[0],
                                 version=version, edit_channel=channel)
                return self.reply(html.encode(), 'text/html; charset=utf-8', preview=True, edit_preview=bool(channel))
            if path.startswith('/api/project/'):
                ident = path.removeprefix('/api/project/')
                return self.json(store.get(ident))
            if path.startswith('/api/history/'):
                ident = path.removeprefix('/api/history/')
                if 'version' in query:
                    snapshot = store.snapshot(ident, preview_version(query['version'][0]))
                    return self.json([{'slug': page['slug'], 'name': page['name']} for page in snapshot.get('pages', [])])
                return self.json(store.history(ident))
            raise KeyError('Страница не найдена.')
        if path in {'/api/research/import', '/api/research/import-xlsx'}:
            payload = self.read(research.LIMIT)
            rows = research_xlsx.read_excel(payload) if path.endswith('-xlsx') else research.read_csv(payload)
            with store.connect() as db:
                data = research.save_dataset(db, query.get('name', [''])[0], rows)
                game_trend_updates.observe(db, data)
            return self.json({'id': data['id'], 'name': data['name']})
        if path == '/api/games/import':
            raw = self.read(games.LIMIT)
            with store.connect() as db:
                db.execute('BEGIN IMMEDIATE')
                return self.json(games.import_csv(db, raw))
        if path == '/api/games/import-feed':
            return self.json(game_discovery.import_feed(store, query.get('feed', [''])[0], self.read(game_discovery.LIMIT)))
        if path == '/api/cannibalization/import':
            project = store.get(query.get('id', [''])[0])
            report = cannibalization.read_csv(self.read(1024 * 1024))
            with store.connect() as db:
                analytics.save_query_pages(db, project['id'], report)
            return self.json(cannibalization.compare(project, directory, report))
        if path == '/api/experiments/observations':
            params = [query.get(key, [''])[0] for key in ('metric', 'start', 'end')]
            return self.json(experiments.read_observations(self.read(4 * 1024 * 1024), *params))
        if path == '/api/competitors/file':
            params = {key: values[0] for key, values in query.items()}
            project = store.get(params.get('id'))
            params['width'] = int(params.get('width', '0'))
            address, report = competitors.capture(project, directory, params, self.read(IMPORT_LIMIT))
            with store.connect() as db:
                db.execute('BEGIN IMMEDIATE')
                result = competitors.store_snapshot(db, project['id'], address, report)
            return self.json(result)
        if path == '/api/backlinks/import':
            params = {key: values[0] for key, values in query.items()}
            project = store.get(params.get('id'))
            raw = self.read(backlinks.LIMIT)
            with store.connect() as db:
                report = backlinks.import_report(db, project['id'], params, raw)
            return self.json(report)
        if path == '/api/rank-tracker/import':
            project = store.get(query.get('id', [''])[0])
            raw = self.read(rank_tracker.CSV_LIMIT)
            with store.connect() as db:
                db.execute('BEGIN IMMEDIATE')
                count = rank_tracker.import_csv(db, project['id'], raw, notifications=telegram_events.enabled(db, 'rank'))
            return self.json({'imported': count})
        if path == '/api/finance/import':
            project = store.get(query.get('id', [''])[0])
            payload = self.read(finance.CSV_LIMIT)
            with store.connect() as db:
                count = finance.import_csv(db, project['id'], payload)
            return self.json({'imported': count})
        if path == '/api/restore-backup':
            return self.json(restore_backup(self.read(LIMIT), store))
        if path == '/api/profile/restore':
            return self.profile_zip('upload')
        if path == '/api/user-templates/import':
            return self.json({'imported': user_templates.import_library(self.read(LIMIT), store)})
        if path == '/api/link-checks/restore':
            payload = self.read(MEDIA_LIMIT)
            if any(len(query.get(key, ())) != 1 for key in ('id', 'revision', 'name', 'confirmed')):
                raise ValueError('Укажите проект, версию и имя файла.')
            return self.json(resource_integrity.restore_original(
                store, query['id'][0], int(query['revision'][0]), query['name'][0],
                query['confirmed'][0] == '1', payload))
        if path == '/api/media':
            raw, suffix = prepare_media(self.read(MEDIA_LIMIT))
            name = f'{sha256(raw).hexdigest()}.{suffix}'
            existed = (directory / name).is_file()
            write_asset(directory, name, raw)
            return self.json({'name': name, 'existed': existed})
        if path == '/api/fonts/upload':
            raw = self.read(FONT_LIMIT)
            info = inspect_font(raw)
            name = f'{sha256(raw).hexdigest()}.{info["extension"]}'
            write_asset(directory, name, raw)
            return self.json(dict(info, file=name))
        if path == '/api/import-file':
            report = {}
            imported = store.create(import_file(self.read(IMPORT_LIMIT), report))
            return self.json(dict(imported, import_report=report))
        if path == '/api/import-queue/file':
            options = {key: query.get(key, [''])[0] == '1' for key in ('capture_styles', 'render_dynamic')}
            return self.json(import_queue.enqueue_file(store, query.get('name', [''])[0], self.read(IMPORT_LIMIT), options), 202)
        if path == '/api/import-capture/file':
            options = {'render_dynamic': query.get('dynamic', [''])[0] == '1'}
            token = self.server.import_captures.start(options, html_file=self.read(IMPORT_LIMIT))
            return self.json({'token': token, 'sections': list(self.server.import_captures.get(token).sections)})
        limit = serp_archive.REQUEST_LIMIT if path == '/api/serp-archive/add' else 2 * 1024 * 1024
        data = json.loads(self.read(limit))
        if not isinstance(data, dict):
            raise ValueError('Некорректный запрос.')
        if path == '/api/import-queue/urls':
            return self.json(import_queue.enqueue_urls(store, data), 202)
        if path == '/api/import-queue/control':
            return self.json(import_queue.control(store, data))
        if path == '/api/mobile-video/optimize':
            payload, original_bytes = video_processing.optimize(data, directory)
            return self.reply(payload, 'video/mp4', original_bytes=original_bytes)
        if path == '/api/fonts/google':
            raw, info = google_fonts.download(data.get('family'), data.get('weight'), data.get('style'))
            write_asset(directory, info['file'], raw)
            return self.json(info)
        if path in {'/api/fonts/check', '/api/fonts/woff2'}:
            name = data.get('file', '')
            if not isinstance(name, str) or not FONT_FILE.fullmatch(name):
                raise ValueError('Выберите файл шрифта.')
            candidate = asset_path(name, directory)
            if not candidate:
                raise KeyError('Файл шрифта не найден.')
            with candidate.open('rb') as stream:
                raw = stream.read(FONT_LIMIT + 1)
            if path.endswith('/woff2'):
                compressed = compress_woff2(raw)
                filename = sha256(compressed).hexdigest() + '.woff2'
                write_asset(directory, filename, compressed)
                return self.json({'file': filename, 'original_bytes': len(raw), 'bytes': len(compressed)})
            return self.json(inspect_font(raw, data.get('text', '')))
        if path in {'/api/serp-archive/add', '/api/serp-archive/list', '/api/serp-archive/detail', '/api/serp-archive/period'}:
            project = store.get(data.get('id'))
            with store.connect() as db:
                if path.endswith('/add'):
                    result = serp_archive.create(db, project['id'], data)
                elif path.endswith('/list'):
                    result = serp_archive.listing(db, project['id'], data.get('query', ''), data.get('offset', 0))
                elif path.endswith('/period'):
                    result = serp_archive.period(db, project['id'], data.get('snapshot'), data.get('start', ''))
                else:
                    result = serp_archive.detail(db, project['id'], data.get('snapshot'))
            return self.json(result)
        if path in {'/api/compliance', '/api/compliance/index', '/api/compliance/save', '/api/compliance/history', '/api/compliance/source'}:
            project = store.get(data.get('id'))
            country = data.get('country')
            if path.endswith('/source'):
                return self.json(compliance.check_source(store, project['id'], data))
            with store.connect() as db:
                if path.endswith('/index'):
                    result = compliance.index(db, project['id'])
                elif path.endswith('/history'):
                    result = compliance.history(db, project['id'], country, data.get('category'))
                else:
                    if path.endswith('/save'):
                        db.execute('BEGIN IMMEDIATE')
                        compliance.record(db, project['id'], data)
                    result = compliance.overview(db, project, country)
            return self.json(result)
        if path in {'/api/research/intent', '/api/research/intent/save'}:
            ident = store.get(data.get('id'))['id']
            with store.connect() as db:
                result = search_intent.save(db, ident, data) if path.endswith('/save') else search_intent.saved(db, ident)
            return self.json(result)
        if path in {'/api/research/keywords', '/api/research/keywords/export', '/api/research/keywords/excel',
                    '/api/research/competition', '/api/research/competition/export', '/api/research/competition/excel'}:
            with store.connect() as db:
                dataset = research.get_dataset(db, data.get('id'))
            rows = research.filtered_rows(dataset['rows'], data.get('filters', {}))
            competition = '/competition' in path
            result = (keyword_research.competition if competition else keyword_research.lookup)(rows, data)
            if path.endswith('/excel'):
                return self.reply(keyword_research.export_excel(result['rows'], competition),
                                  'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                                  download='low-competition.xlsx' if competition else 'keyword-research.xlsx')
            if path.endswith('/export'):
                filename = 'low-competition.csv' if competition else 'keyword-research.csv'
                return self.reply(keyword_research.export_csv(result['rows'], competition),
                                  'text/csv; charset=utf-8', download=filename)
            offset = data.get('offset', 0)
            if type(offset) is not int or not 0 <= offset <= research.MAX_ROWS:
                raise ValueError('Некорректная страница результатов.')
            result['rows'] = result['rows'][offset:offset + keyword_research.PAGE_SIZE]
            return self.json(result)
        if path == '/api/research/source':
            name, rows, source = research_providers.load(data)
            with store.connect() as db:
                dataset = research.save_dataset(db, name, rows, source)
                game_trend_updates.observe(db, dataset)
            return self.json({'id': dataset['id'], 'name': name, 'source': source}, 201)
        if path == '/api/research/combine':
            with store.connect() as db:
                dataset = research.combine_datasets(db, data.get('name'), data.get('datasets'))
                game_trend_updates.observe(db, dataset)
            return self.json({'id': dataset['id'], 'name': dataset['name']}, 201)
        if path in {'/api/research/comparisons', '/api/research/comparisons/save'}:
            with store.connect() as db:
                dataset = data.get('id')
                if not isinstance(dataset, str):
                    raise ValueError('Выберите исследование.')
                if path.endswith('/save'):
                    return self.json(research.save_comparison(db, dataset, data), 201)
                return self.json(research.comparisons(db, dataset))
        if path == '/api/research/project':
            with store.connect() as db:
                dataset = research.get_dataset(db, data.get('id'))
            rows = research.filtered_rows(dataset['rows'], data.get('filters', {}))
            return self.json(store.create(research.draft_project(rows, data.get('row'))), 201)
        if path in {'/api/research/query', '/api/research/export', '/api/research/export-xlsx'}:
            with store.connect() as db:
                dataset = research.get_dataset(db, data.get('id'))
            filters, weights = data.get('filters', {}), research.weights_from(data.get('weights'))
            rows = research.select_rows(dataset['rows'], filters, weights)
            if path.endswith('/export'):
                return self.reply(research.export_csv(rows), 'text/csv; charset=utf-8', download='geo-research.csv')
            if path.endswith('/export-xlsx'):
                return self.reply(research.export_excel(dataset['name'], rows, filters, weights, dataset['source']),
                                  'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                                  download='geo-research.xlsx')
            offset = data.get('offset', 0)
            if type(offset) is not int or offset < 0:
                raise ValueError('Некорректная страница результатов.')
            return self.json({'total': len(rows), 'rows': rows[offset:offset + 50],
                              'countries': research.summarize_countries(rows), 'source': dataset['source']})
        if path == '/api/publish':
            project = store.get(data.get('id'))
            if project['revision'] != data.get('revision'):
                raise Conflict('Открыта устаревшая версия проекта. Обновите редактор перед деплоем.')
            result, target, team = publishing.publish(project, directory, data)
            with store.connect() as db:
                saved = publishing.record(db, project, result, target, team)
                if data.get('check_after_publish') is True:
                    deployment_checks.schedule(db, 'vercel', saved)
            return self.json(saved)
        if path == '/api/publish/status':
            with store.connect() as db:
                previous = publishing.get_deployment(db, data.get('id'), data.get('deployment'))
            if previous['status'] in publishing.FINAL_STATES:
                return self.json(previous)
            result = publishing.refresh(previous, data)
            with store.connect() as db:
                saved = publishing.update(db, previous, result)
                deployment_checks.activate(db, 'vercel', saved)
            return self.json(saved)
        if path == '/api/publish/rollback/prepare':
            return self.json(vercel_rollbacks.prepare(store, data))
        if path == '/api/publish/rollback/run':
            return self.json(vercel_rollbacks.run(store, data))
        if path == '/api/publish/rollback/status':
            return self.json(vercel_rollbacks.status(store, data))
        if path == '/api/publish/rollback/history':
            ident = store.get(data.get('id'))['id']
            with store.connect() as db:
                return self.json(vercel_rollbacks.history(db, ident))
        if path == '/api/deployment-checks/run':
            return self.json(deployment_checks.run(store, data))
        if path == '/api/deployment-checks/history':
            with store.connect() as db:
                return self.json(deployment_checks.history(db, data))
        if path == '/api/scheduled-publish/plan':
            return self.json(self.server.scheduled_publisher.plan(data))
        if path == '/api/scheduled-publish/confirm':
            return self.json(self.server.scheduled_publisher.confirm(data))
        if path == '/api/scheduled-publish/cancel':
            return self.json(self.server.scheduled_publisher.cancel(data))
        if path == '/api/scheduled-publish/history':
            return self.json(self.server.scheduled_publisher.history(data))
        if path == '/api/batch-publish/prepare':
            return self.json(batch_publish.prepare(store, data))
        if path == '/api/batch-publish/run':
            return self.json(batch_publish.run(store, data))
        if path in {'/api/batch-publish/status', '/api/batch-publish/history'}:
            with store.connect() as db:
                result = batch_publish.status(db, data.get('batch')) if path.endswith('/status') else batch_publish.history(db)
            return self.json(result)
        if path == '/api/cannibalization':
            project = store.get(data.get('id'))
            with store.connect() as db:
                report = cannibalization.saved(db, project['id'])
            return self.json(cannibalization.compare(project, directory, report) if report else None)
        if path == '/api/experiments/package':
            with TemporaryFile() as stream:
                experiment_sites.write_package(store, data, stream)
                size = stream.tell()
                stream.seek(0)
                return self.reply(stream, 'application/zip', download='ab-site.zip', file_size=size)
        if path == '/api/experiments/start':
            return self.json(self.server.experiment_preview.start(store, data))
        if path == '/api/experiments/status':
            return self.json(self.server.experiment_preview.status())
        if path == '/api/experiments/stop':
            self.server.experiment_preview.stop(data.get('trial'))
            return self.json(None)
        if path == '/api/experiments/results':
            project = store.get(data.get('id'))
            with store.connect() as db:
                report = experiment_sites.import_results(db, project['id'], data.get('result'))
            return self.json(report)
        if path == '/api/experiments/record':
            with store.connect() as db:
                report = experiments.record(db, data)
            return self.json(report)
        if path == '/api/experiments/history':
            project = store.get(data.get('id'))
            with store.connect() as db:
                return self.json(experiments.history(db, project['id']))
        if path.startswith('/api/analytics/segments/'):
            action = path.removeprefix('/api/analytics/segments/')
            project = store.get(data.get('id'))
            if action == 'sample':
                return self.reply(traffic_segments.csv_data(data.get('group')), 'text/csv; charset=utf-8',
                                  download='traffic-sample.csv')
            if action == 'load':
                report = traffic_segments.load(data)
                return self.json(traffic_segments.save(store, project, report))
            with store.connect() as db:
                if action == 'history':
                    return self.json(traffic_segments.history(db, project['id']))
                if action == 'delete':
                    traffic_segments.remove(db, project['id'], data.get('report'), data.get('confirmed'))
                    result = traffic_segments.history(db, project['id'])
                elif action in ('open', 'export'):
                    result = traffic_segments.saved(db, project, data.get('report'))
                    if action == 'export':
                        if result.get('revision') != data.get('revision'):
                            raise Conflict('Изменилась версия проекта. Откройте отчёт заново.')
                        return self.reply(traffic_segments.csv_data(result['group'], result),
                                          'text/csv; charset=utf-8', download='traffic-segments.csv')
                else:
                    raise KeyError('Неизвестный запрос аналитики.')
            return self.json(result)
        if path == '/api/analytics/load':
            ident = store.get(data.get('id'))['id']
            provider = analytics.field(data, 'provider')
            adapter = traffic_analytics if provider in traffic_analytics.PROVIDERS else analytics
            attempted = datetime.now(UTC).isoformat()
            try:
                report = adapter.load(data)
            except (analytics.ProviderError, QuotaExhausted) as error:
                with store.connect() as db:
                    analytics.record_connection(db, ident, provider, analytics.field(data, 'target'), attempted, error.code)
                raise
            with store.connect() as db:
                adapter.save_report(db, ident, report)
                analytics.record_connection(db, ident, report['provider'], report['target'], attempted, 'ok')
            return self.json(report)
        if path == '/api/analytics/export':
            project = store.get(data.get('id'))
            with store.connect() as db:
                reports = analytics.saved_reports(db, project['id'])
            report = next((item for item in reports if item['provider'] == data.get('provider')), None)
            if report is None:
                raise KeyError('Сохранённый отчёт не найден.')
            if report['provider'] in traffic_analytics.PROVIDERS:
                return self.reply(traffic_analytics.export_csv(report), 'text/csv; charset=utf-8', download='traffic-analytics.csv')
            return self.reply(analytics.export_csv(report), 'text/csv; charset=utf-8', download='search-analytics.csv')
        if path == '/api/agent/plan':
            return self.json(studio_agent.plan(store, data))
        if path == '/api/agent/status':
            with store.connect() as db:
                return self.json(studio_agent.info(db, data.get('id')))
        if path in ('/api/agent/run', '/api/agent/reject', '/api/agent/apply'):
            return self.json(studio_agent.step(store, path.split('/')[-1], data))
        if path == '/api/agent/build':
            return self.reply(studio_agent.build(store, data.get('id')), 'application/zip', download='agent-sites.zip')
        if path == '/api/wizard/prepare':
            return self.json(site_wizard.prepare(store, data))
        if path == '/api/wizard/review':
            return self.json(site_wizard.review(store, data.get('draft')))
        if path == '/api/wizard/create':
            return self.json(site_wizard.create(store, data))
        if path == '/api/themes/generate':
            return self.json(theme_studio.generate(store, data))
        if path == '/api/themes/save':
            with store.connect() as db:
                preset = theme_studio.save(db, data)
            return self.json(preset)
        if path == '/api/themes/apply':
            return self.json(theme_studio.apply(store, data))
        if path == '/api/design-assistant/prepare':
            return self.json(self.server.design_edits.prepare(store, data))
        if path == '/api/design-assistant/discard':
            self.server.design_edits.discard(data.get('draft'))
            return self.json(None)
        if path == '/api/design-assistant/apply':
            return self.json(self.server.design_edits.apply(store, data))
        if path == '/api/ai/generate':
            project = store.get(data.get('id'))
            if project['revision'] != data.get('revision'):
                raise Conflict('Открыта устаревшая версия проекта.')
            context = ''
            if data.get('game') and data.get('operation') != 'describe_image':
                with store.connect() as db:
                    context = games.ai_context(games.lookup(db, data['game']))
            operation = 'alt' if data.get('operation') == 'describe_image' else 'text'
            with api_spend.bind(store, project['id'], operation, data):
                if data.get('operation') == 'structure':
                    with store.connect() as db:
                        revision, groups = cluster_plans.read_plan(db, data.get('dataset'))
                    draft = ai_content.structure_draft(project, data, revision, groups)
                else:
                    draft = ai_content.make_draft(project, data, context, directory=directory)
            with store.connect() as db:
                ai_content.save_draft(db, draft)
            return self.json(draft)
        if path == '/api/ai/apply':
            project = store.get(data.get('id'))
            with store.connect() as db:
                draft = ai_content.get_draft(db, project['id'], data.get('draft'))
            return self.json(ai_content.apply_draft(store, project, draft, data.get('revision')))
        if path == '/api/ai/images/generate':
            project = store.get(data.get('id'))
            with api_spend.bind(store, project['id'], 'image', data):
                result = self.server.ai_image_drafts.create(project['id'], data)
            return self.json(result)
        if path == '/api/ai/images/keep':
            project = store.get(data.get('id'))
            draft = self.server.ai_image_drafts.get(project['id'], data.get('draft'))
            with store.connect() as db:
                return self.json(ai_images.keep(db, directory, draft, data))
        if path == '/api/mcp/archive':
            return self.reply(mcp_proposals.archive(store, data), 'application/zip', download='studio.zip')
        if path == '/api/mcp/review':
            return self.json(mcp_proposals.review(store, data.get('id'), data.get('proposal'),
                                                  data.get('decision'), data.get('revision'),
                                                  data.get('confirmed'), data.get('destructive')))
        if path == '/api/page':
            return self.json(change_page(store, data))
        if path == '/api/research/cluster-plan/project':
            with store.connect() as db:
                db.execute('BEGIN IMMEDIATE')
                project = cluster_plans.draft_site(db, data.get('id'), data.get('revision'), data.get('name'))
                ident = store.insert(db, project)
            return self.json(store.get(ident))
        if path in {'/api/research/cluster-plan', '/api/research/cluster-plan/edit',
                    '/api/research/cluster-plan/export'}:
            ident = data.get('id')
            if path.endswith('/edit'):
                with store.connect() as db:
                    db.execute('BEGIN IMMEDIATE')
                    revision = cluster_plans.edit(db, ident, data)
                return self.json({'revision': revision})
            with store.connect() as db:
                revision, groups = cluster_plans.read_plan(db, ident)
            if path.endswith('/export'):
                return self.reply(keywords.export_clusters(groups, include_pages=True),
                                  'text/csv; charset=utf-8', download='keyword-cluster-plan.csv')
            return self.json(cluster_plans.listing(revision, groups, data.get('offset', 0), data.get('query', '')))
        if path in {'/api/research/clusters', '/api/research/clusters/export'}:
            with store.connect() as db:
                dataset = research.get_dataset(db, data.get('id'))
            weights = dict.fromkeys(research.FACTORS, 1)
            rows = research.select_rows(dataset['rows'], data.get('filters', {}), weights)
            groups = keywords.clusters(rows)
            if path.endswith('/export'):
                return self.reply(keywords.export_clusters(groups), 'text/csv; charset=utf-8', download='keyword-clusters.csv')
            offset = data.get('offset', 0)
            if type(offset) is not int or offset < 0:
                raise ValueError('Некорректная страница кластеров.')
            return self.json({'total': len(groups), 'groups': groups[offset:offset + 25]})
        if path == '/api/cloudflare/deploy':
            project = store.get(data.get('id'))
            if project['revision'] != data.get('revision'):
                raise Conflict('Открыта устаревшая версия проекта.')
            result = cloudflare_pages.publish(project, directory, data)
            with store.connect() as db:
                saved = cloudflare_pages.record(db, project, result)
                if data.get('check_after_publish') is True:
                    deployment_checks.schedule(db, 'cloudflare', saved)
            return self.json(saved)
        if path == '/api/cloudflare/production/prepare':
            return self.json(cloudflare_production.prepare(store, data))
        if path == '/api/cloudflare/production/apply':
            return self.json(cloudflare_production.apply(store, data))
        if path == '/api/cloudflare/production/reconcile':
            return self.json(cloudflare_production.reconcile(store, data))
        if path == '/api/cloudflare/logs':
            with store.connect() as db:
                saved = cloudflare_pages.get(db, data.get('id'), data.get('deployment'))
            return self.json(cloudflare_pages.logs(saved, data))
        if path == '/api/access/status':
            return self.json(self.server.gateway.status())
        if path == '/api/access/start':
            return self.json(self.server.gateway.start(data))
        if path == '/api/access/test':
            return self.json(self.server.gateway.status(test=True))
        if path == '/api/access/stop':
            self.server.gateway.close()
            return self.json(self.server.gateway.status())
        if path == '/api/github-sync/journal':
            return self.json(github_sync.journal(store, data.get('id')))
        if path == '/api/github-sync/create':
            return self.json(github_sync.create_repository(data))
        if path == '/api/github-sync/compare':
            return self.json(self.server.sync.prepare(data))
        if path == '/api/github-sync/apply':
            return self.json(self.server.sync.apply(data))
        if path == '/api/github-pages/prepare':
            return self.json(github_pages.prepare(store, store.get(data.get('id')), data))
        if path == '/api/github-pages/prepare-rollback':
            return self.json(github_pages.prepare_rollback(store, store.get(data.get('id')), data))
        if path == '/api/github-pages/publish':
            return self.json(github_pages.publish(store, store.get(data.get('id')), data))
        if path == '/api/github-pages/status':
            project = store.get(data.get('id'))
            return self.json(github_pages.refresh(store, project['id'], data))
        if path == '/api/github-pages/verify':
            project = store.get(data.get('id'))
            return self.json(github_pages.verify(store, project['id'], data.get('plan')))
        if path == '/api/sftp/prepare':
            return self.json(sftp_publish.prepare(store, store.get(data.get('id')), data))
        if path == '/api/sftp/prepare-rollback':
            return self.json(sftp_publish.prepare_rollback(store, store.get(data.get('id')), data))
        if path == '/api/sftp/publish':
            return self.json(sftp_publish.publish(store, store.get(data.get('id')), data))
        if path == '/api/sftp/status':
            project = store.get(data.get('id'))
            return self.json(sftp_publish.reconcile(store, project['id'], data))
        if path == '/api/sftp/verify':
            project = store.get(data.get('id'))
            return self.json(sftp_publish.verify(store, project['id'], data.get('plan')))
        if path == '/api/cloudflare/status':
            with store.connect() as db:
                previous = cloudflare_pages.get(db, data.get('id'), data.get('deployment'))
            if previous['status'] in cloudflare_pages.DONE:
                return self.json(previous)
            result = cloudflare_pages.refresh(previous, data)
            with store.connect() as db:
                saved = cloudflare_pages.update(db, previous, result)
                deployment_checks.activate(db, 'cloudflare', saved)
            return self.json(saved)
        if path == '/api/media-library/metadata':
            with store.connect() as db:
                media_library.update(db, data, directory)
            return self.json({'saved': True})
        if path == '/api/media-library/transform':
            project = store.get(data.get('id'))
            copies = image_processing.prepare(data, directory)
            with store.connect() as db:
                db.execute('BEGIN IMMEDIATE')
                items = media_library.store_copies(db, directory, project, copies)
            return self.json({'items': items})
        if path == '/api/games/save':
            with store.connect() as db:
                db.execute('BEGIN IMMEDIATE')
                saved = games.save(db, data)
                if 'discovery' in data:
                    game_discovery.review(db, data['discovery'], saved['id'])
            return self.json(saved)
        if path == '/api/games/feed':
            with store.connect() as db:
                db.execute('BEGIN IMMEDIATE')
                feed = game_discovery.add_feed(db, data)
            return self.json(feed)
        if path == '/api/games/scan':
            return self.json(game_discovery.scan(store, data.get('feed')))
        if path == '/api/games/schedule':
            with store.connect() as db:
                game_discovery.schedule(db, data.get('feed'), data.get('hours'))
            return self.json({'saved': True})
        if path == '/api/games/review':
            with store.connect() as db:
                game_discovery.review(db, data.get('discovery'))
            return self.json({'reviewed': True})
        if path == '/api/games/trend-alerts/review':
            with store.connect() as db:
                game_trend_updates.acknowledge(db, data)
            return self.json({'reviewed': True})
        if path == '/api/games/trends':
            with store.connect() as db:
                db.execute('BEGIN IMMEDIATE')
                game_monitor.save(db, data.get('game'), data)
                result = game_monitor.report(db, data['game'])
            return self.json(result)
        if path == '/api/games/project':
            with store.connect() as db:
                game = games.lookup(db, data.get('game'))
            return self.json(store.create(games.make_project(game, data.get('template'))))
        if path == '/api/competitors/reference-list':
            store.get(data.get('id'))
            return self.json(reference_analysis.REFERENCES)
        if path == '/api/competitors/check-path':
            ident = store.get(data.get('id'))['id']
            return self.json(competitor_paths.check(store, ident, data))
        if path == '/api/competitors/patterns':
            ident = store.get(data.get('id'))['id']
            with store.connect() as db:
                return self.json(reference_analysis.compare(db, ident, data))
        if path in {'/api/competitors/timeline', '/api/competitors/detail', '/api/competitors/compare',
                    '/api/competitors/studies', '/api/competitors/create', '/api/competitors/load',
                    '/api/competitors/step'}:
            project = store.get(data.get('id'))
            ident = project['id']
            if path.endswith('/step'):
                return self.json(competitor_studies.step(store, ident, data))
            with store.connect() as db:
                if path.endswith('/timeline'):
                    result = competitors.timeline(db, ident, data.get('url'))
                elif path.endswith('/detail'):
                    result = competitors.detail(db, ident, data.get('snapshot'))
                elif path.endswith('/compare'):
                    result = competitors.compare(db, ident, data.get('first'), data.get('second'))
                    result['checks'] = competitor_paths.saved(db, ident, result['before']['snapshot'],
                                                              result['after']['snapshot'])
                elif path.endswith('/studies'):
                    result = competitor_studies.listing(db, ident)
                elif path.endswith('/create'):
                    result = competitor_studies.create(db, project, data)
                else:
                    result = competitor_studies.load(db, ident, data.get('study'))
            return self.json(result)
        if path == '/api/competitors/scan':
            project = store.get(data.get('id'))
            observation = {}
            try:
                address, report = competitors.capture(project, directory, data, observation=observation)
            except ValueError:
                url = data.get('url')
                if isinstance(url, str) and len(url) <= 2000 and competitors.external(url.strip()):
                    with store.connect() as db:
                        competitors.record_failure(db, project['id'], url.strip(), observation.get('status'))
                raise
            with store.connect() as db:
                db.execute('BEGIN IMMEDIATE')
                result = competitors.store_snapshot(db, project['id'], address, report)
            return self.json(result)
        if path == '/api/competitors/plan':
            project = store.get(data.get('id'))
            with store.connect() as db:
                result = competitors.export_plan(db, project['id'], data.get('snapshot'))
            return self.reply(result, 'text/csv; charset=utf-8', download='content-plan.csv')
        if path == '/api/competitors/references':
            project = store.get(data.get('id'))
            with store.connect() as db:
                return self.json(competitors.reference_summary(db, project['id']))
        if path == '/api/competitors/history':
            project = store.get(data.get('id'))
            with store.connect() as db:
                return self.json(competitors.search(db, project['id'], data.get('url', '')))
        if path == '/api/internal-links':
            project = store.get(data.get('id'))
            if 'revision' in data and (type(data['revision']) is not int or data['revision'] != project['revision']):
                raise Conflict('Версия проекта изменилась. Обновите список ссылок.')
            slug = data.get('page', '')
            if not isinstance(slug, str):
                raise ValueError('Некорректная страница.')
            return self.json(internal_links.suggestions(project, slug, manual=data.get('manual') is True))
        if path == '/api/internal-links/apply':
            return self.json(internal_links.apply(store, data))
        if path == '/api/site-health/check':
            project = store.get(data.get('id'))
            report = site_health.capture(data.get('url'))
            with store.connect() as db:
                return self.json(site_health.save(db, project['id'], report))
        if path == '/api/site-health/schedule':
            return self.json(health_scheduler.configure(store, data))
        if path == '/api/telegram/settings':
            return self.json(self.server.telegram.configure(data))
        if path == '/api/telegram/test':
            return self.json(self.server.telegram.test(data))
        if path == '/api/updates/check':
            return self.json(self.server.updates.check(data))
        if path == '/api/updates/prepare':
            return self.json(self.server.updates.prepare(data))
        if path == '/api/domain-registration/check':
            project = store.get(data.get('id'))
            report = domain_expiration.inspect(data.get('domain'))
            with store.connect() as db:
                return self.json(domain_expiration.save(db, project['id'], report))
        if path == '/api/domain-registration/reminders':
            project = store.get(data.get('id'))
            with store.connect() as db:
                return self.json(domain_expiration.configure(db, project['id'], data.get('domain'), data.get('days')))
        if path == '/api/dns/inspect':
            project = store.get(data.get('id'))
            report = dns_diagnostics.inspect(data)
            with store.connect() as db:
                db.execute('BEGIN IMMEDIATE')
                telegram_events.observe_dns(db, project['id'], report)
            return self.json(report)
        if path == '/api/dns/cloudflare':
            store.get(data.get('id'))
            return self.json(dns_manager.read(data))
        if path == '/api/dns/prepare':
            return self.json(dns_manager.prepare(store, store.get(data.get('id')), data))
        if path == '/api/dns/apply':
            return self.json(dns_manager.commit(store, store.get(data.get('id')), data))
        if path == '/api/domain-finder/generate':
            return self.json(domain_finder.generate(data))
        if path == '/api/domain-finder/check':
            project = store.get(data.get('id')) if data.get('id') else None
            result = domain_finder.public_checks(data)
            if project:
                with store.connect() as db:
                    for report in result['rows']:
                        domain_evidence.remember(db, project['id'], 'registration', report)
            return self.json(result)
        if path == '/api/domain-finder/registrar':
            return self.json(domain_finder.registrar_checks(data))
        if path == '/api/domain-archive/history':
            project = store.get(data.get('id')) if data.get('id') else None
            result = domain_archive.history(data.get('name'))
            if project:
                with store.connect() as db:
                    domain_evidence.remember(db, project['id'], 'index', result)
            return self.json(result)
        if path in {'/api/domain-archive/timeline', '/api/domain-archive/names'}:
            project = store.get(data.get('id'))
            with store.connect() as db:
                if path.endswith('/names'):
                    return self.json(domain_evidence.names(db, project['id']))
                return self.json(domain_evidence.timeline(db, project['id'], data))
        if path == '/api/domain-archive/analyze':
            project = store.get(data.get('id')) if data.get('id') else None
            report = domain_archive.analyze(data)
            if project is not None:
                with store.connect() as db:
                    domain_evidence.remember(db, project['id'], 'capture', report)
                    report['backlinks'] = domain_archive.backlink_evidence(db, project['id'], report['name'])
            return self.json(report)
        if path == '/api/site-migration/prepare':
            return self.json(site_migration.prepare(store, store.get(data.get('id')), data))
        if path == '/api/site-migration/verify':
            project = store.get(data.get('id'))
            return self.json(site_migration.verify(store, project['id'], data.get('migration'), data.get('offset', 0)))
        if path == '/api/connection-diagnostics/run':
            project = store.get(data.get('id'))
            return self.json(connection_diagnostics.run(store, project['id'], data))
        if path in ('/api/indexing/diagnostics', '/api/indexing/diagnostics-csv'):
            report = index_diagnostics.report(store, data)
            if path.endswith('-csv'):
                return self.reply(index_diagnostics.export_csv(report), 'text/csv; charset=utf-8',
                                  download='index-diagnostics.csv')
            return self.json(report)
        if path == '/api/indexing/monitor':
            return self.json(indexing.monitor(store, data))
        if path == '/api/indexing/inspect':
            return self.json(indexing.run(store, data))
        if path == '/api/research/trends':
            with store.connect() as db:
                dataset = research.get_dataset(db, data.get('id'))
            offset = data.get('offset', 0)
            if type(offset) is not int or offset < 0:
                raise ValueError('Некорректная страница результатов.')
            rows = research.filtered_rows(dataset['rows'], data.get('filters', {}))
            return self.json(trends.period_report(rows, data, offset) if 'period' in data else trends.compare(rows, offset))
        if path == '/api/research/forecast':
            return self.json(trends.scenarios(data.get('volume'), data.get('ctrs'), data.get('exposure', 100)))
        if path in {'/api/backlinks/list', '/api/backlinks/view', '/api/backlinks/export'}:
            project = store.get(data.get('id'))
            with store.connect() as db:
                offset = data.get('offset', 0)
                if path.endswith('/list'):
                    return self.json(backlinks.listing(db, project['id'], offset))
                if path.endswith('/view'):
                    return self.json(backlinks.view(db, project['id'], data.get('report'),
                                                    data.get('state', 'all'), data.get('query', ''), offset))
                payload = backlinks.export(db, project['id'], data.get('report'))
            return self.reply(payload, 'text/csv; charset=utf-8', download='backlink-history.csv')
        if path in {'/api/rank-tracker/series', '/api/rank-tracker/history'}:
            project = store.get(data.get('id'))
            with store.connect() as db:
                db.execute('BEGIN')
                offset = data.get('offset', 0)
                if path.endswith('/series'):
                    return self.json(rank_tracker.series_list(db, project['id'], offset))
                return self.json(rank_tracker.history(db, project['id'], data.get('series'), offset))
        if path == '/api/finance/budget':
            project = store.get(data.get('id'))
            with store.connect() as db:
                updated = finance.budget(db, project['id'], data)
            return self.json(updated)
        if path in {'/api/spend/report', '/api/spend/quote', '/api/spend/rate', '/api/spend/limit', '/api/spend/settle'}:
            project = store.get(data.get('id'))['id']
            action = path.rsplit('/', 1)[1]
            with store.connect() as db:
                db.execute('BEGIN' if action in ('report', 'quote') else 'BEGIN IMMEDIATE')
                if action == 'report':
                    result = api_spend.report(db, project, data.get('offset', 0))
                elif action == 'quote':
                    result = {'estimate': api_spend.evaluate(db, project, api_spend.rate_key(data), api_spend.utc_day())}
                elif action == 'rate':
                    result = api_spend.set_rate(db, data)
                elif action == 'limit':
                    result = api_spend.set_limit(db, project, data)
                else:
                    result = api_spend.settle(db, project, data)
            return self.json(result)
        if path in ('/api/finance/report', '/api/finance/add', '/api/finance/export', '/api/finance/export-xlsx'):
            project = store.get(data.get('id'))
            with store.connect() as db:
                if path.endswith('/report'):
                    db.execute('BEGIN')
                    return self.json(finance.report(db, project['id'], data.get('month'), data.get('offset', 0)))
                if path.endswith('/export'):
                    return self.reply(finance.export(db, project['id']), 'text/csv; charset=utf-8', download='finance.csv')
                if path.endswith('/export-xlsx'):
                    return self.reply(finance.export_excel(db, project['id']),
                                      'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                                      download='finance.xlsx')
                finance.record(db, project['id'], data)
            return self.json({'saved': True})
        if path == '/api/components/save':
            project = store.get(data.get('id'))
            if project['revision'] != data.get('revision'):
                raise Conflict('Проект изменился. Откройте актуальную версию.')
            with store.connect() as db:
                saved = components.save(db, project, data)
            return self.json(saved)
        if path == '/api/components/block':
            with store.connect() as db:
                return self.json(components.instantiate(db, data.get('component')))
        if path == '/api/components/insert':
            with store.connect() as db:
                content = components.bundle(db, data.get('component'))
            return self.json(components.insert(store, data, content))
        if path == '/api/palettes/save':
            with store.connect() as db:
                palette = themes.save_palette(db, data)
            return self.json(palette)
        if path == '/api/user-templates/save':
            project = store.get(data.get('id'))
            if project['revision'] != data.get('revision'):
                raise Conflict('Проект изменился. Откройте актуальную версию.')
            with store.connect() as db:
                result = user_templates.save(db, project, data.get('name'), data)
            return self.json(result)
        if path in {'/api/user-templates/update', '/api/user-templates/duplicate'}:
            ident = data.get('template')
            if not isinstance(ident, str):
                raise ValueError('Выберите сохранённый шаблон.')
            with store.connect() as db:
                result = (user_templates.update(db, ident, data) if path.endswith('/update')
                          else user_templates.duplicate(db, ident, data.get('name')))
            return self.json(result)
        if path == '/api/user-templates/create':
            with store.connect() as db:
                snapshot = user_templates.read(db, data.get('template'), data.get('name'))
            return self.json(store.create(snapshot))
        if path == '/api/new':
            index = data.get('index')
            if type(index) is not int or not 0 <= index < len(catalog):
                raise ValueError('Шаблон не найден.')
            return self.json(store.create(catalog[index]))
        if path == '/api/block':
            kind = data.get('kind')
            if kind not in TYPES:
                raise ValueError('Тип блока не найден.')
            return self.json(dict(block(kind, TYPES[kind], default_body(kind)), alt=''))
        if path == '/api/demo-settings':
            return self.json(clean_demo(data))
        if path == '/api/favicon-vector':
            vector = clean_vector(data)
            if not vector:
                raise ValueError('Выберите значок и цвет.')
            return self.reply(vector_svg(vector), 'image/svg+xml')
        if path == '/api/animations/save':
            with store.connect() as db:
                return self.json(animations.save_preset(db, data))
        if path == '/api/import-url':
            include_gallery = data.get('include_gallery') is True
            image_assets = directory if data.get('include_image') is True or include_gallery else None
            report = {}
            favicon_assets = directory if data.get('include_favicon') is True else None
            imported = store.create(import_url(data.get('url'), image_assets, include_gallery, report,
                                               favicon_assets=favicon_assets))
            return self.json(dict(imported, import_report=report))
        if path == '/api/import-capture/start':
            token = self.server.import_captures.start(data, directory)
            return self.json({'token': token, 'sections': list(self.server.import_captures.get(token).sections)})
        if path == '/api/import-capture/finish':
            return self.json(self.server.import_captures.finish(store, data.get('token'), data.get('styles')))
        if path == '/api/import-capture/component/prepare':
            return self.json(self.server.import_captures.prepare_group(directory, data))
        if path == '/api/import-capture/component/save':
            content = self.server.import_captures.prepared_group(data)
            with store.connect() as db:
                return self.json(components.save_group(db, data.get('name'), content))
        if path == '/api/import-capture/component/insert':
            return self.json(components.insert(store, data, self.server.import_captures.prepared_group(data)))
        if path == '/api/import-capture/screenshots':
            source = self.server.import_captures.get(data.get('token'))
            if source.project is None:
                raise ValueError('Завершите импорт проекта перед захватом снимков.')
            project = store.snapshot(*source.project, include_current=True)
            return self.json(site_screenshots.take_pair(source.document, import_capture.CAPTURE_POLICY,
                                                       project, directory, data.get('width')))
        if path == '/api/design-reconstruction/draft':
            reference = None
            if data.get('token') is not None:
                capture = self.server.import_captures.get(data['token'])
                styles = import_capture.validate_measurements(data.get('styles'), capture.probes)
                reference = design_reconstruction.source_structure(capture, styles)
            billing = store.get(data['budget_project'])['id'] if data.get('budget_project') else None
            with api_spend.bind(store, billing, 'design', data):
                result = self.server.design_drafts.generate(data, reference)
            return self.json(result)
        if path == '/api/design-reconstruction/create':
            return self.json(self.server.design_drafts.create(store, data.get('draft'), as_template=data.get('template') is True))
        if path == '/api/duplicate':
            project = store.get(data.get('id'))
            project['name'] = project['name'][:130] + ' — копия'
            project['base'] = ''
            return self.json(store.create(project))
        if path == '/api/bulk-updates/blocks':
            return self.json(bulk_updates.compatible_blocks(store, data))
        if path == '/api/bulk-updates/preview':
            return self.json({'projects': bulk_updates.preview(store, data)})
        if path == '/api/bulk-updates/apply':
            return self.json({'backups': bulk_updates.apply(store, data)})
        if path in {'/api/bulk-styles/preview', '/api/bulk-styles/apply', '/api/bulk-styles/backups'}:
            if path.endswith('/preview'):
                return self.json({'projects': bulk_styles.preview(store, data)})
            if path.endswith('/apply'):
                return self.json({'backups': bulk_styles.apply(store, data)})
            with store.connect() as db:
                return self.json(bulk_styles.backups(db, data.get('offset', 0)))
        if path == '/api/site-dashboard':
            with store.connect() as db:
                return self.json(site_dashboard.report(db, directory, data))
        if path == '/api/site-center/list':
            with store.connect() as db:
                return self.json(site_center.listing(db, directory, data))
        if path == '/api/site-center/organize':
            return self.json(site_center.organize(store, data))
        if path == '/api/site-center/audit':
            return self.json(site_center.audit_batch(store, data.get('projects')))
        if path == '/api/site-center/export':
            return self.reply(site_center.export_batch(store, data.get('projects')),
                              'application/zip', download='selected-sites.zip')
        if path == '/api/activity':
            with store.connect() as db:
                return self.json(activity.listing(db, data.get('id', ''), data.get('offset', 0)))
        if path in {'/api/history/comments', '/api/history/comment'}:
            with store.connect() as db:
                if path.endswith('/comment'):
                    db.execute('BEGIN IMMEDIATE')
                    comments = activity.comment(db, data.get('id'), data.get('revision'), data.get('text'))
                else:
                    comments = activity.revision_info(db, data.get('id'), data.get('revision'))
            return self.json(comments)
        if path == '/api/save':
            return self.json(store.save(data.get('id'), data, data.get('revision')))
        if path == '/api/code-fragment':
            if any(not isinstance(data.get(key), str) or len(data[key]) > 12000 for key in ('html', 'css', 'js')):
                raise ValueError('Максимум 12 000 символов в каждом поле кода.')
            return self.json(code_fragment(data['html']))
        if path == '/api/code-page':
            project = store.get(data.get('id'))
            slug = data.get('page', '')
            if not isinstance(slug, str) or type(data.get('revision')) is not int:
                raise ValueError('Выберите страницу и её текущую версию.')
            if project['revision'] != data['revision']:
                raise Conflict('Проект изменился. Откройте актуальную версию.')
            fields = code_fields({key: data.get(key) for key in CODE_FIELDS})
            result = code_fragment(fields['html'])
            if error := css_error(fields['css']):
                result['errors'].append(error)
            if data.get('preview') is True and not result['errors']:
                html, assets = render(project, directory, preview=True, slug=slug, code_override={'html': fields['html']})
                result['document'] = dict(html=html, stylesheet=(WEB / 'site.css').read_text(encoding='utf-8'),
                                          images=image_processing.code_preview_images(assets, directory))
            else:
                page_data(project, slug)
            return self.json(result)
        if path == '/api/restore':
            return self.json(store.restore(data.get('id'), data.get('version'), data.get('revision')))
        if path == '/api/backup':
            return self.reply(make_backup(data, directory), 'application/zip', download='project-backup.zip')
        if path == '/api/profile/backup':
            return self.profile_zip('backup')
        if path == '/api/profile/schedule':
            return self.json(self.server.profile_scheduler.configure(data))
        if path in ('/api/profile/schedule/download', '/api/profile/schedule/restore'):
            return self.profile_zip(path.rsplit('/', 1)[-1], data.get('name'))
        if path == '/api/profile/open':
            if self.server.open_profile is None:
                raise ValueError('Открытие отдельного окна доступно в настольной Studio.')
            self.server.open_profile(profile_archive.restored_profile(store.root, data.get('profile')))
            return self.json({'opened': True})
        if path == '/api/content-refresh':
            return self.json(content_refresh.build(store, data))
        if path == '/api/content-duplicates':
            selected = duplicate_content.identifiers(data.get('projects'))
            return self.json(duplicate_content.compare([store.get(ident) for ident in selected]))
        if path == '/api/content-review':
            return self.json(editorial.review(clean(data), data.get('quality_query', '')))
        if path == '/api/content-replace':
            return self.json(editorial.edit(store, data))
        if path in ('/api/links/library', '/api/links/csv', '/api/links/history'):
            with store.connect() as db:
                db.execute('BEGIN')
                if path == '/api/links/csv':
                    payload = link_manager.library_csv(db, data)
                elif path == '/api/links/history':
                    return self.json(link_manager.change_history(db, data.get('id'), data.get('offset', 0)))
                else:
                    return self.json(link_manager.library(db, data))
            return self.reply(payload, 'text/csv; charset=utf-8', download='links.csv')
        if path == '/api/links/preview':
            preview, _ = link_manager.plan(store, data)
            return self.json(preview)
        if path == '/api/links/apply':
            return self.json(link_manager.apply_library(store, data))
        if path == '/api/links/list':
            project = store.get(data.get('id'))
            return self.json(link_manager.listing(project, data.get('query', ''), data.get('offset', 0)))
        if path == '/api/link-checks/run':
            return self.json(link_checks.run(store, data))
        if path == '/api/link-checks/history':
            ident = store.get(data.get('id'))['id']
            with store.connect() as db:
                return self.json(link_checks.history(db, ident))
        if path == '/api/links/update':
            return self.json(link_manager.update(store, data))
        if path == '/api/links/replace-selected':
            return self.json(link_manager.update_many(store, data))
        if path == '/api/seo-report':
            return self.json(seo_report.build(store, data))
        if path == '/api/audit-performance':
            return self.json(performance_audit.run(store, data))
        if path == '/api/audit-site':
            return self.json(check_site(clean(data), directory))
        if path == '/api/mobile-performance':
            return self.json(mobile_performance(clean(data), directory, data.get('audit_page', '')))
        if path == '/api/mobile-load/start':
            project = store.snapshot(data.get('id'), preview_version(str(data.get('revision'))), include_current=True)
            slug = data.get('page', '')

            def prepare(prefix):
                html, assets = render(project, directory, preview=True, slug=slug, preview_resources=prefix)
                return html.encode(), assets

            return self.json({'url': self.server.mobile_loads.start(data.get('profile'), prepare)})
        if path == '/api/mobile-load/stop':
            token = data.get('token')
            if not isinstance(token, str) or not re.fullmatch(r'[a-f0-9]{32}', token):
                raise ValueError('Неизвестный сеанс замера.')
            self.server.mobile_loads.close(token)
            return self.json({'ok': True})
        if path == '/api/audit-mobile':
            return self.json(mobile_audit(clean(data), directory, data.get('audit_page', '')))
        if path == '/api/auto-responsive/plan':
            return self.json(auto_responsive.plan(store, data))
        if path == '/api/auto-responsive/apply':
            return self.json(auto_responsive.apply(store, data))
        if path == '/api/audit':
            return self.json(audit(clean(data), directory, data.get('audit_page', '')))
        if path == '/api/export':
            return self.reply(export(clean(data), directory), 'application/zip', download='site.zip')
        raise KeyError('Действие не найдено.')

class StudioServer(ThreadingHTTPServer):
    request_queue_size = 64

    def server_close(self):
        if hasattr(self, 'gateway'):
            self.gateway.close()
        if hasattr(self, 'experiment_preview'):
            self.experiment_preview.close()
        super().server_close()

    def serve_forever(self, poll_interval=0.5):
        stop = threading.Event()
        monitors = [threading.Thread(target=target, args=(self.store, stop), daemon=True)
                    for target in (health_scheduler.monitor, deployment_checks.monitor, game_discovery.monitor)]
        monitors.append(threading.Thread(target=self.scheduled_publisher.monitor, args=(stop,), daemon=True))
        monitors.append(threading.Thread(target=self.telegram.monitor, args=(stop,), daemon=True))
        monitors.append(threading.Thread(target=self.import_queue.monitor, args=(stop,), daemon=True))
        monitors.append(threading.Thread(target=self.profile_scheduler.monitor, args=(stop,), daemon=True))
        for monitor in monitors:
            monitor.start()
        try:
            super().serve_forever(poll_interval)
        finally:
            stop.set()
            for monitor in monitors:
                monitor.join(timeout=0.2)


def make_server(root, port=0, open_profile=None):
    server = StudioServer(('127.0.0.1', port), Handler)
    server.store = Store(root)
    server.sync = github_sync.Sync(server.store)
    server.gateway = access_gateway.Gateway(server.store)
    server.open_profile = open_profile
    server.experiment_preview = experiment_sites.Preview()
    server.design_edits = design_assistant.Drafts()
    server.profile_archive_lock = threading.Lock()
    server.profile_scheduler = profile_schedule.Scheduler(server.store, server.profile_archive_lock)
    server.ai_image_drafts = ai_images.Drafts()
    server.mobile_loads = mobile_load.Runs()
    server.import_captures = import_capture.Captures()
    server.import_queue = import_queue.ImportQueue(server.store)
    server.design_drafts = design_reconstruction.Drafts()
    server.scheduled_publisher = scheduled_publish.Scheduler(server.store)
    server.telegram = telegram_notifications.Notifier(server.store)
    server.updates = desktop_updates.Updates(server.store)
    with server.store.connect() as db:
        research.create_tables(db)
        import_queue.create_tables(db)
        compliance.create_tables(db)
        search_intent.create_tables(db)
        cluster_plans.create_tables(db)
        publishing.create_tables(db)
        scheduled_publish.create_tables(db)
        vercel_rollbacks.create_tables(db)
        deployment_checks.create_tables(db)
        batch_publish.create_tables(db)
        analytics.create_tables(db)
        experiments.create_tables(db)
        theme_studio.create_tables(db)
        site_wizard.create_tables(db)
        studio_agent.create_tables(db)
        traffic_analytics.create_tables(db)
        traffic_segments.create_tables(db)
        ai_content.create_tables(db)
        mcp_proposals.create_tables(db)
        cloudflare_pages.create_tables(db)
        cloudflare_production.create_tables(db)
        github_pages.create_tables(db)
        github_sync.create_tables(db)
        access_gateway.create_tables(db)
        sftp_publish.create_tables(db)
        media_library.create_tables(db)
        games.create_tables(db)
        game_discovery.create_tables(db)
        game_monitor.create_tables(db)
        competitors.create_tables(db)
        competitor_studies.create_tables(db)
        site_health.create_tables(db)
        domain_expiration.create_tables(db)
        domain_evidence.create_tables(db)
        dns_manager.create_tables(db)
        site_migration.create_tables(db)
        connection_diagnostics.create_tables(db)
        health_scheduler.create_tables(db)
        link_checks.create_tables(db)
        indexing.create_tables(db)
        performance_audit.create_tables(db)
        finance.create_tables(db)
        api_spend.create_tables(db)
        rank_tracker.create_tables(db)
        serp_archive.create_tables(db)
        backlinks.create_tables(db)
        bulk_styles.create_tables(db)
        components.create_tables(db)
        themes.create_tables(db)
        animations.create_tables(db)
        user_templates.create_tables(db)
        telegram_notifications.create_tables(db)
        desktop_updates.create_tables(db)
        profile_schedule.create_tables(db)
    server.catalog = presets()
    return server

def main():
    default = Path(os.environ.get('LOCALAPPDATA', Path.home() / '.local' / 'share')) / 'SEOHubStudio'
    parser = ArgumentParser(description='SEO Hub Studio')
    parser.add_argument('--data', type=Path, default=default)
    parser.add_argument('--port', type=int, default=0)
    parser.add_argument('--no-browser', action='store_true')
    options = parser.parse_args()
    with make_server(options.data, options.port) as server:
        url = f'http://127.0.0.1:{server.server_port}'
        print(url, flush=True)
        if not options.no_browser:
            threading.Thread(target=webbrowser.open, args=(url,), daemon=True).start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass

if __name__ == '__main__':
    main()
