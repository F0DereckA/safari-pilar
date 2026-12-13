"""Preparación automática e idempotente del entorno local para Venta Safari."""

from __future__ import annotations

import importlib.util
import os
import secrets
import subprocess
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

CORE_MODULES = (
    'django',
    'cryptography',
    'corsheaders',
    'dotenv',
    'openpyxl',
    'docx',
    'tzdata',
)

SQLITE_CORE_PACKAGES = (
    'Django>=5.0.0,<7.0.0',
    'tzdata>=2024.1',
    'asgiref>=3.8.0',
    'sqlparse>=0.5.0',
    'python-dotenv>=1.0.0',
    'django-cors-headers>=4.3.0',
    'cryptography>=42.0.0',
    'openpyxl>=3.1.5',
    'python-docx>=1.2.0',
)


def faltan_modulos_core() -> list[str]:
    """Retorna los módulos indispensables que aún no están disponibles en este Python."""
    return [mod for mod in CORE_MODULES if importlib.util.find_spec(mod) is None]


def asegurar_archivo_env(base_dir: Path) -> bool:
    """Crea un archivo .env seguro para entorno local si aún no existe."""
    env_path = base_dir / '.env'
    if env_path.exists():
        return False

    secret_key = secrets.token_urlsafe(50)
    pii_key = secrets.token_urlsafe(32)
    contenido = "\n".join([
        "# Configuracion local generada automaticamente por scripts/preparar_entorno.py",
        f"SECRET_KEY={secret_key}",
        f"SAFARI_PII_KEY={pii_key}",
        "DEBUG=True",
        "SAFARI_DEMO_MODE=True",
        "SESSION_INACTIVITY_TIMEOUT=900",
        "ALLOWED_HOSTS=localhost,127.0.0.1,127.0.0.2,127.0.0.3,127.0.0.4,127.0.0.5,0.0.0.0",
        (
            "CORS_ALLOWED_ORIGINS=http://localhost:8000,http://127.0.0.1:8000,"
            "http://127.0.0.2:8000,http://127.0.0.3:8000,http://127.0.0.4:8000,http://127.0.0.5:8000"
        ),
        (
            "CSRF_TRUSTED_ORIGINS=http://localhost:8000,http://127.0.0.1:8000,"
            "http://127.0.0.2:8000,http://127.0.0.3:8000,http://127.0.0.4:8000,http://127.0.0.5:8000"
        ),
        "SECURE_SSL_REDIRECT=False",
        "SAFARI_TRUST_PROXY=False",
        "DB_ENGINE=sqlite",
        "",
    ])
    env_path.write_text(contenido, encoding='utf-8')
    return True


def instalar_dependencias(base_dir: Path) -> None:
    """Instala requirements.txt o el núcleo SQLite si un driver externo falla en Python nuevo."""
    faltantes = faltan_modulos_core()
    if not faltantes:
        return

    print(f"[Safari Setup] Faltan dependencias ({', '.join(faltantes)}). Instalando...")
    req_file = base_dir / 'requirements.txt'
    res = subprocess.run(
        [sys.executable, '-m', 'pip', 'install', '-r', str(req_file)],
        cwd=str(base_dir),
    )
    if res.returncode == 0 and not faltan_modulos_core():
        return

    print(
        "[Safari Setup] Falló algún driver opcional de BD externa; "
        "instalando núcleo compatible con SQLite local..."
    )
    res_core = subprocess.run(
        [sys.executable, '-m', 'pip', 'install', *SQLITE_CORE_PACKAGES],
        cwd=str(base_dir),
    )
    restantes = faltan_modulos_core()
    if res_core.returncode != 0 or restantes:
        version_py = f"{sys.version_info.major}.{sys.version_info.minor}"
        raise RuntimeError(
            f"No se pudieron instalar las dependencias base ({', '.join(restantes)}) en Python {version_py}. "
            "Si estás en Python 3.15 sin compilador/wheels para cryptography, instala Python 3.14 "
            "('winget install Python.Python.3.14'), borra la carpeta 'venv' y vuelve a ejecutar el iniciador."
        )


def ejecutar_manage(base_dir: Path, *args: str, capture: bool = False) -> subprocess.CompletedProcess[str]:
    """Ejecuta un comando de manage.py con el intérprete activo."""
    env = os.environ.copy()
    env.setdefault('PYTHONIOENCODING', 'utf-8')
    return subprocess.run(
        [sys.executable, str(base_dir / 'manage.py'), *args],
        cwd=str(base_dir),
        env=env,
        text=True,
        capture_output=capture,
        check=True,
    )


def base_datos_vacia(base_dir: Path) -> bool:
    """Comprueba si aún no existen locales ni usuarios registrados en la base de datos."""
    codigo = (
        "from django.contrib.auth.models import User; "
        "from ventas.models import PuntoVenta; "
        "print('EMPTY' if (not User.objects.exists() or not PuntoVenta.objects.exists()) else 'READY')"
    )
    res = ejecutar_manage(base_dir, 'shell', '-c', codigo, capture=True)
    return 'EMPTY' in res.stdout.splitlines()[-1:]


def main() -> int:
    """Prepara .env, dependencias, migraciones y población inicial idempotente."""
    try:
        instalar_dependencias(BASE_DIR)
        if asegurar_archivo_env(BASE_DIR):
            print("[Safari Setup] Archivo .env local creado con claves criptográficas únicas.")

        print("[Safari Setup] Verificando migraciones de base de datos...")
        ejecutar_manage(BASE_DIR, 'migrate', '--noinput')

        if base_datos_vacia(BASE_DIR):
            print("[Safari Setup] Cargando locales, mesas, productos y usuarios demo iniciales...")
            ejecutar_manage(BASE_DIR, 'poblar_safari')

        print("[Safari Setup] Entorno verificado y listo para iniciar.")
        return 0
    except Exception as exc:
        print(f"\n[ERROR Safari Setup] {exc}", file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
