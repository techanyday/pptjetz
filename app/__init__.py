import os
from datetime import datetime
from dotenv import load_dotenv

# Load environment variables at startup
env_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), '.env')
print("Loading .env from:", os.path.abspath(env_path))
load_dotenv(env_path)

import traceback

from flask import Flask, jsonify, request, g
from flask_login import LoginManager, current_user
from flask_sqlalchemy import SQLAlchemy
from flask_migrate import Migrate
from flask_cors import CORS
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.exceptions import HTTPException
from oauthlib.oauth2 import WebApplicationClient
import uuid

# Initialize extensions
db = SQLAlchemy()
migrate = Migrate()
login_manager = LoginManager()

# OAuth 2 client setup
GOOGLE_CLIENT_ID = os.getenv("GOOGLE_OAUTH_CLIENT_ID")
GOOGLE_CLIENT_SECRET = os.getenv("GOOGLE_OAUTH_CLIENT_SECRET")

def create_app():
    # Allow OAuth over HTTP in development
    if os.environ.get('FLASK_ENV') == 'development':
        os.environ['OAUTHLIB_INSECURE_TRANSPORT'] = '1'

    # Create Flask app
    app = Flask(
        __name__,
        static_folder='static',  # Relative to the app package
        static_url_path='/static'
    )
    
    # Configure CORS
    CORS(app, resources={
        r"/*": {
            "origins": [
                "http://localhost:5000",
                "https://pptjet-dev.onrender.com",
                "https://pptjet.com"
            ],
            "supports_credentials": True
        }
    })
    
    # Print static folder absolute path for debugging
    print(f"Debug - Static folder absolute path: {os.path.abspath(os.path.join(os.path.dirname(__file__), 'static'))}")
    
    # Environment variables already loaded at startup
    
    # Load admin email list from environment (comma-separated)
    admin_emails_env = os.getenv('ADMIN_EMAILS', '')
    app.config['ADMIN_EMAILS'] = [e.strip().lower() for e in admin_emails_env.split(',') if e.strip()]

    # Configure app
    app.config['GENERATED_FOLDER'] = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'generated')
    # Prefer SECRET_KEY, but support FLASK_SECRET_KEY as a fallback (for some hosts)
    app.config['SECRET_KEY'] = (
        os.environ.get('SECRET_KEY')
        or os.environ.get('FLASK_SECRET_KEY')
        or os.urandom(24)
    )
    app.config['SQLALCHEMY_DATABASE_URI'] = os.getenv('DATABASE_URL', 'sqlite:///app.db')
    app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
    
    # Initialize extensions
    db.init_app(app)
    migrate.init_app(app, db)
    login_manager.init_app(app)
    login_manager.login_view = 'main.login'
    
    # Optional: Log presence of Hugging Face token (masked for safety)
    hf_token = os.environ.get('HF_API_TOKEN')
    tg_key = os.environ.get('TOGETHER_API_KEY')
    if hf_token:
        print(f"Debug - Hugging Face token detected ({hf_token[:8]}…)")
    elif tg_key:
        print("Debug - Using Together AI key detected for text generation.")
    # If neither key is present, remain silent to avoid misleading warnings.
    
    # Store OAuth client creds in config for downstream helpers
    app.config["GOOGLE_OAUTH_CLIENT_ID"] = GOOGLE_CLIENT_ID
    app.config["GOOGLE_OAUTH_CLIENT_SECRET"] = GOOGLE_CLIENT_SECRET

    # Configure OAuth client
    client_secrets = {
        "web": {
            "client_id": os.getenv("GOOGLE_OAUTH_CLIENT_ID"),
            "client_secret": os.getenv("GOOGLE_OAUTH_CLIENT_SECRET"),
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "auth_provider_x509_cert_url": "https://www.googleapis.com/oauth2/v1/certs",
            "redirect_uris": [
                "http://localhost:5000/login/callback",
                "https://pptjet-dev.onrender.com/login/callback",
                "https://pptjet.com/login/callback"
            ],
            "javascript_origins": [
                "http://localhost:5000",
                "https://pptjet-dev.onrender.com",
                "https://pptjet.com"
            ]
        }
    }

    # Configure OAuth client
    client = WebApplicationClient(client_secrets["web"]["client_id"])
    app.config['OAUTH_CLIENT'] = client

    # Flask-Login helper to retrieve a user from our db
    @login_manager.user_loader
    def load_user(user_id):
        from .models import User
        return User.get(user_id)
    
    # Import models so Alembic and dev auto-create can detect them
    from .presentation_log import PresentationLog  # noqa: F401
    from .models import BlogPost  # noqa: F401
    from .models import LLMCall, Pricing, ProviderCost  # noqa: F401

    # Register blueprint with URL prefix
    from .routes import bp as main_bp
    app.register_blueprint(main_bp, url_prefix='/')
    # Blog API
    from .blog import bp as blog_bp
    app.register_blueprint(blog_bp, url_prefix='/api/blog')
    
    # Make `user` and ad flags available in templates
    @app.context_processor
    def inject_user():
        from flask import request
        from .content_pages import get_content_page
        path = (request.path or "").lower()
        # Disable ads on admin and blog admin routes
        ads_enabled = not (path.startswith("/admin"))
        is_render = bool(
            os.environ.get("RENDER")
            or os.environ.get("RENDER_SERVICE_ID")
            or os.environ.get("RENDER_INSTANCE_ID")
        )
        return {
            "user": current_user,
            "IS_RENDER": is_render,
            "FB_APP_ID": os.environ.get("FB_APP_ID", ""),
            "EZOIC_ENABLED": os.environ.get("EZOIC_ENABLED", "0") == "1",
            "ADSENSE_ENABLED": os.environ.get("ADSENSE_ENABLED", "0") == "1",
            "ADS_ENABLED": ads_enabled,
            # Optional AdSense placement slots for homepage
            "ADSENSE_CLIENT": os.environ.get("ADSENSE_CLIENT", "ca-pub-6405372608012962"),
            "ADS_HOME_ABOVE_FEATURES": os.environ.get("ADS_HOME_ABOVE_FEATURES", ""),
            "ADS_HOME_BELOW_FEATURES": os.environ.get("ADS_HOME_BELOW_FEATURES", ""),
            "ADS_HOME_SIDEBAR_LEFT": os.environ.get("ADS_HOME_SIDEBAR_LEFT", ""),
            "ADS_HOME_SIDEBAR_RIGHT": os.environ.get("ADS_HOME_SIDEBAR_RIGHT", ""),
            # Reused responsive ad units for content pages and guided flow steps
            "ADS_CONTENT_MID_SLOT": os.environ.get("ADS_CONTENT_MID_SLOT", "2523725868"),
            "ADS_CONTENT_END_SLOT": os.environ.get("ADS_CONTENT_END_SLOT", "1754118419"),
            "ADS_FLOW_TOP_SLOT": os.environ.get("ADS_FLOW_TOP_SLOT", "2523725868"),
            "ADS_FLOW_BOTTOM_SLOT": os.environ.get("ADS_FLOW_BOTTOM_SLOT", "7907957016"),
            "ADS_FLOW_SIDEBAR_LEFT_SLOT": os.environ.get("ADS_FLOW_SIDEBAR_LEFT_SLOT", "6319439915"),
            "ADS_FLOW_SIDEBAR_RIGHT_SLOT": os.environ.get("ADS_FLOW_SIDEBAR_RIGHT_SLOT", "5229719529"),
            # Webpushr config
            "WEBPUSHR_APP_KEY": os.environ.get("WEBPUSHR_APP_KEY", ""),
            "PUSH_ENABLED": os.environ.get("PUSH_ENABLED", "0") == "1",
            # Meta Pixel
            "META_PIXEL_ENABLED": os.environ.get("META_PIXEL_ENABLED", "0") == "1",
            "META_PIXEL_ID": os.environ.get("META_PIXEL_ID", "1784365095778916"),
            "BING_UET_ENABLED": os.environ.get("BING_UET_ENABLED", "0") == "1",
            "BING_UET_TAG_ID": os.environ.get("BING_UET_TAG_ID", ""),
            # Google Search Console site verification (URL-prefix property via meta tag)
            "GOOGLE_SITE_VERIFICATION": os.environ.get("GOOGLE_SITE_VERIFICATION", ""),
            # SEO content-page metadata (answer, last updated, key facts, FAQs)
            "content_page": get_content_page(request.path),
        }
    
    # Add debug prints for template loading
    print(f"Template folder path: {app.template_folder}")
    print(f"Static folder path: {app.static_folder}")
    
    # Ensure the generated and uploads directories exist
    os.makedirs(os.path.join(os.path.dirname(app.root_path), 'generated'), exist_ok=True)
    uploads_dir = os.path.join(app.static_folder, 'uploads', 'blog')
    os.makedirs(uploads_dir, exist_ok=True)
    
    # SQLite safety net (development only): opt-in auto-create tables
    # To use locally: set FLASK_ENV=development and AUTO_CREATE_TABLES=1
    try:
        uri = app.config.get('SQLALCHEMY_DATABASE_URI', '') or ''
        if (
            uri.startswith('sqlite')
            and os.environ.get('FLASK_ENV') == 'development'
            and os.environ.get('AUTO_CREATE_TABLES') == '1'
        ):
            from sqlalchemy import inspect as _sa_inspect
            with app.app_context():
                insp = _sa_inspect(db.engine)
                expected = {"users", "presentation_logs", "blog_posts", "llm_calls", "pricing", "provider_costs"}
                missing = [t for t in expected if not insp.has_table(t)]
                if missing:
                    print(f"DB init (dev): creating missing tables {missing} via db.create_all()")
                    db.create_all()
    except Exception as _e:
        print(f"Warning: failed to auto-create tables: {_e}")

    try:
        skip_db_startup = (
            os.environ.get("PPTJET_SKIP_DB_STARTUP_TASKS") == "1"
            or (
                os.environ.get("FLASK_ENV") == "development"
                and not str(app.config.get("SQLALCHEMY_DATABASE_URI") or "").startswith("sqlite")
            )
        )
        if skip_db_startup:
            raise RuntimeError("optional database startup tasks disabled")
        with app.app_context():
            from sqlalchemy import inspect as _sa_inspect
            insp = _sa_inspect(db.engine)
            if insp.has_table("blog_posts"):
                slug = "pptjet-is-now-listed-on-saashub"
                existing = BlogPost.query.filter_by(slug=slug).first()
                if not existing:
                    post = BlogPost(
                        title="PPTJet is now listed on SaaSHub",
                        slug=slug,
                        summary="PPTJet is approved and listed on SaaSHub under AI / Design Tools.",
                        content=(
                            "<p>PPTJet is now listed on SaaSHub under AI / Design Tools — "
                            "<a href=\"https://www.saashub.com/pptjet?utm_source=badge&utm_campaign=badge&utm_content=pptjet&badge_variant=color&badge_kind=approved\">view the listing here</a>."
                            "</p>"
                            "<p>If you’re new to PPTJet, you can start from the <a href=\"/\">homepage</a> or try the "
                            "<a href=\"/investor-pitch-deck-generator\">Investor Pitch Deck Generator</a>."
                            "</p>"
                        ),
                        published=True,
                        published_at=datetime.utcnow(),
                        author_id=None,
                    )
                    db.session.add(post)
                    db.session.commit()
    except Exception as _e:
        if skip_db_startup:
            print("Info: skipped optional database startup inspection/seeding")
        else:
            print(f"Warning: failed to seed SaaSHub blog post: {_e}")
    
    # Prefer http in development (local) to match OAuth redirect URIs, https in prod
    is_dev = os.environ.get('FLASK_ENV') == 'development'
    app.config['PREFERRED_URL_SCHEME'] = 'http' if is_dev else 'https'

    # Ensure Flask respects X-Forwarded-Proto/Host headers so generated URLs use HTTPS and correct host on Render
    app.wsgi_app = ProxyFix(app.wsgi_app, x_proto=1, x_host=1)

    @app.before_request
    def _assign_trace_id() -> None:
        try:
            incoming = (request.headers.get("X-Trace-Id") or "").strip()
        except Exception:
            incoming = ""
        g.trace_id = incoming or uuid.uuid4().hex

    @app.after_request
    def _attach_trace_id(resp):
        try:
            tid = getattr(g, "trace_id", None)
            if tid:
                resp.headers["X-Trace-Id"] = str(tid)
        except Exception:
            pass
        return resp

    @app.after_request
    def _inject_content_page_answer(resp):
        try:
            if request.method != "GET" or resp.status_code != 200:
                return resp
            if "text/html" not in (resp.content_type or ""):
                return resp
            from .content_pages import get_content_page
            page = get_content_page(request.path)
            if not page:
                return resp
            html = resp.get_data(as_text=True)
            if '<p class="content-answer">' in html:
                return resp
            idx = html.find("</h1>")
            if idx == -1:
                return resp
            from markupsafe import escape
            parts = []
            answer = page.get("answer")
            if answer:
                parts.append(f'<p class="content-answer">{escape(answer)}</p>')
            last_updated = page.get("last_updated")
            if last_updated and request.path != "/" and "Last updated" not in html:
                parts.append(f'<p class="content-last-updated"><strong>Last updated:</strong> {escape(last_updated)}</p>')
            if not parts:
                return resp
            insert_at = idx + len("</h1>")
            block = "\n" + "\n".join(parts) + "\n"
            resp.set_data(html[:insert_at] + block + html[insert_at:])
        except Exception:
            pass
        return resp

    @app.after_request
    def _inject_content_page_ads(resp):
        try:
            if request.method != "GET" or resp.status_code != 200:
                return resp
            if "text/html" not in (resp.content_type or ""):
                return resp
            if resp.is_streamed or request.path == "/" or request.path.startswith("/admin"):
                return resp
            if os.environ.get("ADSENSE_ENABLED", "0") != "1":
                return resp
            from .content_pages import get_content_page
            if not get_content_page(request.path):
                return resp
            html = resp.get_data(as_text=True)
            if "pptjet-incontent-ad" in html:
                return resp
            # Leave pages that already carry several ad units alone
            if html.count('class="adsbygoogle"') >= 3:
                return resp
            client = os.environ.get("ADSENSE_CLIENT", "ca-pub-6405372608012962")

            def _ad_block(slot, label):
                return (
                    f'\n<div class="pptjet-incontent-ad my-10 rounded-xl border border-gray-200 bg-gray-50 p-3 text-center" '
                    f'aria-label="Advertisement">'
                    f'<span class="mb-1 block text-[10px] font-semibold uppercase tracking-widest text-gray-400">Advertisement</span>'
                    f'<ins class="adsbygoogle" style="display:block; min-height:120px;" '
                    f'data-ad-client="{client}" data-ad-slot="{slot}" data-ad-format="auto" '
                    f'data-full-width-responsive="true"></ins></div>'
                    f'<script>(adsbygoogle = window.adsbygoogle || []).push({{}});</script>\n'
                )

            # Content region: after the H1 until the article/main wrapper closes
            region_start = html.find("</h1>")
            if region_start == -1:
                return resp
            region_start += len("</h1>")
            region_end = -1
            for closer in ("</article>", "</main>"):
                j = html.find(closer, region_start)
                if j != -1 and (region_end == -1 or j < region_end):
                    region_end = j
            if region_end == -1:
                region_end = html.find("</body>", region_start)
            if region_end == -1:
                return resp
            # Candidate cut points: after each </section> or before each <h2
            cuts = []
            pos = region_start
            while True:
                i = html.find("</section>", pos, region_end)
                if i == -1:
                    break
                cuts.append(i + len("</section>"))
                pos = cuts[-1]
            pos = region_start
            while True:
                i = html.find("<h2", pos, region_end)
                if i == -1:
                    break
                cuts.append(i)
                pos = i + 3
            cuts = sorted(set(cuts))
            if len(cuts) < 2:
                return resp
            inserts = []
            mid_slot = os.environ.get("ADS_CONTENT_MID_SLOT", "2523725868")
            if mid_slot:
                inserts.append((cuts[1], _ad_block(mid_slot, "mid")))
            if len(cuts) >= 4:
                end_slot = os.environ.get("ADS_CONTENT_END_SLOT", "1754118419")
                if end_slot and region_end > cuts[1] + 600:
                    inserts.append((region_end, _ad_block(end_slot, "end")))
            for idx, block in sorted(inserts, reverse=True):
                html = html[:idx] + block + html[idx:]
            if inserts:
                resp.set_data(html)
        except Exception:
            pass
        return resp

    @app.errorhandler(Exception)
    def _handle_unexpected_error(err: Exception):
        try:
            trace_id = None
            try:
                trace_id = getattr(g, "trace_id", None)
            except Exception:
                trace_id = None

            wants_json = False
            try:
                accept = (request.headers.get("Accept") or "").lower()
                wants_json = ("application/json" in accept) or request.path.startswith("/api/") or request.path == "/export"
            except Exception:
                wants_json = False

            if not wants_json:
                if isinstance(err, HTTPException):
                    return err
                return str(err), 500

            status = 500
            if isinstance(err, HTTPException) and getattr(err, "code", None):
                try:
                    status = int(err.code)
                except Exception:
                    status = 500

            try:
                app.logger.exception("unhandled_error trace_id=%s path=%s", trace_id, request.path)
            except Exception:
                pass

            payload = {
                "ok": False,
                "trace_id": trace_id,
                "error": str(err) or "Request failed",
                "type": err.__class__.__name__,
            }
            return jsonify(payload), status
        except Exception:
            return jsonify({"ok": False, "error": "Request failed"}), 500

    return app
