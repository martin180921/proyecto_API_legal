"""Configuracion de la aplicacion, leida de variables de entorno.

Nada de secretos en el codigo — todo por variables de entorno desde el
primer commit (Reglas de trabajo del desarrollador único).
"""
from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Valores de ejemplo que circulan por el repositorio público (`.env.example`, el
# default de abajo). Ninguno sirve para firmar un JWT de verdad.
CLAVES_DE_EJEMPLO = frozenset({"cambiar-en-produccion", "", "changeme"})

# HS256 firma con HMAC-SHA256: por debajo de 32 bytes la clave tiene menos
# entropía que el propio hash. Es también el mínimo que recomienda RFC 7518 §3.2.
LONGITUD_MINIMA_SECRET_KEY = 32


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        # Sin esto, pydantic añade `input_value={...}` al texto de cualquier
        # ValidationError — o sea, vuelca un fragmento de la configuración en
        # los logs. Y esta configuración contiene secretos: la `DATABASE_URL`
        # lleva la contraseña de Postgres, y `SECRET_KEY` firma los JWT. Un
        # error de validación no puede ser la vía por la que un secreto acaba
        # en los logs de Railway (regla de T4: ni contraseñas ni tokens).
        # Comprobado el 2026-08-08: sin este flag, el mensaje incluía el final
        # de la SECRET_KEY rechazada.
        hide_input_in_errors=True,
    )

    app_env: str = "local"
    log_level: str = "INFO"
    api_v1_prefix: str = "/v1"
    database_url: str = (
        "postgresql+psycopg://api_legal_app:api_legal_app@localhost:5432/api_legal"
    )

    # La aplicación NO usa este campo: quien lee `DATABASE_URL_TEST` es
    # `tests/conftest.py`, y lo hace del entorno con `os.environ`, como siempre.
    # Está declarado solo para que tenerlo en el `.env` no reviente.
    #
    # Por qué reventaba: `.env.example` sugiere poner `DATABASE_URL_TEST` en el
    # `.env`, pero `SettingsConfigDict` prohíbe campos extra, así que seguir el
    # ejemplo al pie de la letra rompía **cualquier** import de este módulo con
    # `ValidationError: extra_forbidden` — y con él `alembic upgrade head`. En
    # CI no se veía porque allí la variable llega como variable de proceso, y
    # pydantic-settings solo aplica «extra forbidden» a lo que lee del archivo.
    #
    # Y no se arregla con `extra="ignore"`: eso taparía también las variables
    # mal escritas, que es justo lo que esta configuración estricta detecta.
    database_url_test: str | None = None

    secret_key: str = "cambiar-en-produccion"

    # `POST /v1/auth/registro` es público, sin límite, y ejecuta bcrypt, que es
    # caro por diseño. Abierto significa dos cosas: cualquiera puede crear
    # organizaciones ilimitadas en la base del piloto, y un puñado de peticiones
    # concurrentes tumba el único proceso de uvicorn que arranca `.railway/railway.ts`.
    #
    # F0 no necesita autoservicio: el piloto es un abogado. El alta se hace con
    # `scripts/crear_organizacion.py`. Cerrado por defecto a propósito — el
    # default seguro es el que protege al que despliega sin leer esto.
    registro_abierto: bool = False

    # URL pública de la API (p. ej. https://miapp.up.railway.app) para los
    # enlaces de los correos de invitación y recuperación. Vacía = el dominio
    # que Railway inyecta (`RAILWAY_PUBLIC_DOMAIN`); fuera de producción, la
    # del request. En producción NUNCA se usa la cabecera Host: un atacante la
    # falsifica y el enlace de recuperación de la víctima apuntaría a su sitio.
    url_publica: str = ""
    railway_public_domain: str = ""

    def base_publica(self, base_del_request: str) -> str | None:
        """Base de los enlaces con token; None = no hay una de confianza."""
        if self.url_publica:
            return self.url_publica.rstrip("/")
        if self.railway_public_domain:
            return f"https://{self.railway_public_domain}"
        if self.app_env != "production":
            return base_del_request.rstrip("/")
        return None

    # Lista blanca de CORS para el SPA (C.2, Bloque C). Vacía = sin CORS, que
    # es el estado seguro por defecto: sin ningún origen en la lista, el
    # navegador bloquea la petición cross-origin antes de que llegue aquí.
    #
    # `str`, no `list[str]`: pydantic-settings decodifica los campos
    # complejos leídos del entorno como JSON *antes* de que corra cualquier
    # validador propio, así que un `.env` con
    # `CORS_ORIGENES=https://a.com,https://b.com` (el formato humano, sin
    # comillas ni corchetes) revienta el arranque con `SettingsError` en vez
    # de parsear. Se guarda como texto y se separa en `cors_origenes_lista`
    # (abajo) — mismo criterio que ya evita este proyecto con `database_url`.
    cors_origenes: str = ""

    # Alertas por correo (Etapa Resultado, regla 7). APAGADAS por defecto: P5
    # sigue abierta y el sistema no afirma cosas con consecuencias legales al
    # abogado hasta cerrarla (ver la nota «Secuencia de tareas tras P5»).
    # `alertas_destino_forzado`: si se define, TODO correo va a esa dirección y
    # no al responsable (modo de prueba: solo Martin). `alertas_proveedor`:
    # `consola` solo registra que enviaría (sin cuerpo); `smtp` envía de verdad.
    alertas_activas: bool = False
    alertas_proveedor: str = "consola"
    alertas_destino_forzado: str = ""
    alertas_ventana_dias: int = 2
    # Resumen preliminar en el correo. Solo `ninguno` (resumen local sin IA)
    # hasta la sesión regulatoria (Ley 1581): ver `app/services/resumen_ia.py`.
    resumen_proveedor: str = "ninguno"
    smtp_host: str = ""
    smtp_puerto: int = 587
    smtp_usuario: str = ""
    smtp_contrasena: str = ""
    smtp_remitente: str = ""

    # Correo de contacto que el conector de la Rama Judicial añade a su
    # `User-Agent` (`api-legal-revisor/1.0 (+mailto:…)`): si la fuente se
    # molesta por el tráfico, tiene a quién escribir en vez de bloquear la IP.
    # Vacío = sin contacto. Sin valor por defecto a propósito: el repositorio
    # es público y un correo personal no debe viajar en él; va en el entorno
    # (`.env` local, variable de Railway).
    contacto_fuente: str = ""

    # Segundos mínimos entre dos peticiones del conector a la Rama. El 1 s
    # original dejó 6 de 8 corridas del cron caídas por un 403 hacia el
    # minuto 1 (23 oct–4 nov 2026); 2 s baja la presión a la mitad. Se puede
    # ajustar desde el entorno (`FUENTE_INTERVALO`) sin volver a desplegar código.
    fuente_intervalo: float = 2.0

    # Pausa (segundos) antes del único reintento tras un 403/429 de la Rama.
    # El 403 de las corridas del cron fue transitorio y cayó casi siempre sobre
    # el último expediente; esperar y reintentar una vez evita cerrar el
    # circuito (y poner el cron en rojo) por un tope pasajero. 0 = sin pausa:
    # el primer rechazo abre el circuito. Ajustable con `FUENTE_ESPERA_RECHAZO`.
    fuente_espera_rechazo: float = 120.0

    # Pausa preventiva: cada `fuente_lote` peticiones el conector espera
    # `fuente_pausa_lote` s. Medido el 2026-11-28 (desde el PC y desde
    # Railway, a 2 s): la Rama da 403 a la petición 71 de una IP en pocos
    # minutos, sin importar el ritmo; las corridas de ~75 peticiones la
    # topaban todos los días. 0 = sin pausas preventivas.
    fuente_lote: int = 60
    fuente_pausa_lote: float = 180.0

    # Radicado que el canario (`app/jobs/canario.py`) consulta cada día para
    # comprobar que la Rama sigue respondiendo con la forma que el conector
    # espera. Es el del spike P4 —ya público en los fixtures—, un proceso
    # grande y estable. Si algún día la Rama lo da de baja, el canario fallará
    # con «ya no existe» y habrá que cambiarlo aquí (`CANARIO_RADICADO`).
    canario_radicado: str = "11001400300520210036900"

    @property
    def cors_origenes_lista(self) -> list[str]:
        return [origen.strip() for origen in self.cors_origenes.split(",") if origen.strip()]

    @field_validator("database_url")
    @classmethod
    def _normalizar_driver(cls, valor: str) -> str:
        """Fuerza el driver psycopg (v3), el único que instala este proyecto.

        Railway inyecta `DATABASE_URL` con el esquema `postgresql://` (y algunos
        proveedores todavía usan `postgres://`). SQLAlchemy interpreta ambos
        como «usa psycopg2», que NO está en requirements.txt — así que la app
        arrancaría bien, respondería `/v1/health`, y reventaría con
        `ModuleNotFoundError: psycopg2` en la primera petición que toque la
        base de datos. Un fallo tardío y confuso por un detalle de esquema.

        Reescribirlo aquí, y no en la variable de entorno de Railway, evita
        depender de que alguien recuerde editarla a mano en cada entorno nuevo.
        Verificado contra Postgres 16 el 2026-08-05.
        """
        for prefijo in ("postgresql://", "postgres://"):
            if valor.startswith(prefijo):
                return "postgresql+psycopg://" + valor[len(prefijo) :]
        return valor

    @model_validator(mode="after")
    def _exigir_secret_key_real_en_produccion(self) -> "Settings":
        """Se niega a arrancar en producción con la clave de ejemplo.

        Sin esto el fallo es silencioso y total: el default
        `cambiar-en-produccion` está en el repositorio **público**, así que si
        T4 se despliega sin la variable real la app arranca, `/v1/health`
        responde 200, el healthcheck de Railway pasa — y cualquiera que lea el
        repo puede firmar un JWT válido para cualquier organización. No hay
        ningún síntoma que delate el problema hasta que alguien lo explota.

        Es el mismo criterio que el normalizador de driver de arriba: se
        resuelve en el código, no confiando en que alguien recuerde poner la
        variable en cada entorno nuevo. Fallar al importar la configuración
        hace que el pre-deploy y el healthcheck de Railway tumben el despliegue,
        que es exactamente lo que se quiere.

        Fuera de `production` no valida nada: en local y en CI la clave de
        ejemplo es la correcta y estorbar ahí no aporta seguridad ninguna.
        """
        if self.app_env != "production":
            return self

        # El valor de la clave NUNCA entra en el mensaje: este ValueError acaba
        # en los logs de Railway (regla de T4: ni contraseñas ni tokens en los
        # logs). Se dice qué pasa y cómo arreglarlo, no cuál es el valor malo.
        if (
            self.secret_key in CLAVES_DE_EJEMPLO
            or len(self.secret_key) < LONGITUD_MINIMA_SECRET_KEY
        ):
            raise ValueError(
                "SECRET_KEY no sirve con APP_ENV=production: es uno de los valores "
                f"de ejemplo del repositorio o mide menos de {LONGITUD_MINIMA_SECRET_KEY} "
                "caracteres. Genera una clave real con\n"
                '    python -c "import secrets; print(secrets.token_urlsafe(64))"\n'
                "y ponla como variable de entorno SECRET_KEY en el servicio de "
                "Railway — nunca en el repositorio ni en la bóveda."
            )
        return self


settings = Settings()
