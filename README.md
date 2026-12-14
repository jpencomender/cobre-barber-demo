# Cobre Barber Studio — demo de reservas (negocio ficticio)

Sitio web de una página, sistema de reservas (Google Calendar o calendario simulado), chatbot de
reservas con simulador web y recordatorios, para una barbería **inventada**. Ningún nombre,
dirección, teléfono, reseña ni cliente corresponde a un negocio o persona real.

## Arranque (un solo comando, sin credenciales)

Requisito: Python 3.11 o superior. **No hay dependencias que instalar.**

```powershell
python run.py
```

| Qué | Dónde |
|---|---|
| Sitio web (landing + reserva) | http://localhost:8000/ |
| Simulador de chat (WhatsApp simulado) | http://localhost:8000/chat |
| Panel del barbero | http://localhost:8000/admin — usuario `marco`, clave `demo1234` (cámbialos en `.env`) |
| Gestionar una cita | enlace `…/gestionar?t=…` que llega al reservar |
| Política de privacidad (ejemplo) | http://localhost:8000/privacidad |

> No abras `web/index.html` con doble clic: la página necesita el servidor (verías `{{nombre}}` y
> "no hay conexión"). Deja corriendo `python run.py` y entra por http://localhost:8000.

Opciones: `python run.py --reset` (borra la base de demo y recarga los datos de ejemplo),
`python run.py --port 8080`.

Sin `.env` el sistema arranca en **modo demo**: calendario simulado en memoria y WhatsApp simulado
(los mensajes quedan en la bitácora del panel y en el simulador de chat; nada sale del equipo).

### Qué probar en la demo

1. **Reservar desde el celular**: en la landing, "Reservar" → servicio → día y hora → datos → confirmación.
   El horario desaparece de la disponibilidad.
2. **Chat**: en `/chat` elige un cliente de ejemplo y escribe "hola". Prueba reservar, "cambiar mi cita",
   "¿cuánto cuesta?", "yape", "persona", o dos mensajes sin sentido (deriva a una persona).
3. **Recordatorios**: al arrancar, en menos de un minuto el proceso programado envía el recordatorio
   de 24 h a *Carla Ejemplo* (cita mañana) y el re-corte a *Luis Prueba* (27 días sin venir).
   *Diego Demo* está dado de baja y no recibe nada. Míralos en el simulador o en el panel.
   (El re-corte solo se envía entre 9:00 y 20:00; el de 24 h, si mañana hay atención.)
4. **Panel**: agenda del día, "Asistió / No asistió", bloquear horario y "Simular evento manual en el
   calendario" (bloquea los cupos que cruza, como un evento creado a mano en Google Calendar).
5. **Gestionar**: abre el enlace de la confirmación para reprogramar o cancelar (hasta 3 h antes).

## Pruebas

```powershell
python -m unittest discover -s tests -t . -v
```

Unas 130 pruebas (unitarias, integración HTTP con servidor real y extremo a extremo de web y chat),
~40 s. Por defecto usan SQLite. Para correr **las mismas** contra Postgres (como en producción):

```powershell
$env:TEST_DATABASE_URL = "postgresql://postgres@127.0.0.1:54329/cobre_test"; python -m unittest discover -s tests -t .
```

(cada prueba borra y recrea el esquema `public` de esa base: usa una base solo para pruebas).

| Archivo | Cubre |
|---|---|
| `tests/test_availability.py` | Disponibilidad: cupos 45+5, margen, 90 min, eventos externos, cambio de día, anticipación |
| `tests/test_fase1_reservas.py` | CA-01 a CA-04, validaciones, doble reserva concurrente, fallo del calendario |
| `tests/test_fase2_web.py` | Página: SEO, JSON-LD, accesibilidad básica, contraste AA, flujo web extremo a extremo |
| `tests/test_fase3_gestion.py` | CA-05, panel del barbero, proveedor Google (con cliente simulado), keep-alive |
| `tests/test_fase4_chatbot.py` | CA-06 y flujos del bot |
| `tests/test_fase5_recordatorios.py` | CA-07 (24 h, 2 h, re-corte, baja, concurrencia) |
| `tests/test_fase6_whatsapp.py` | Webhook, firma `X-Hub-Signature-256`, ventana de 24 h, plantillas |
| `tests/test_despliegue.py` | Configuración para Render, IP real tras el proxy, HTTPS, `noindex`, panel cerrado sin clave |
| `tests/test_produccion.py` | Traducción SQL a Postgres, números de ejemplo protegidos, fallo de Meta sin romper la reserva, enlaces sin números inventados |
| `tests/test_plantillas.py` | Textos de las plantillas (sin doble punto tras "p. m.") |

## Estado por fase

| Fase | Estado | Qué funciona | Qué falta |
|---|---|---|---|
| 1 | ✅ Lista | Modelo de datos (sección 6.3), disponibilidad, calendario Fake, API de reserva. CA-01 a CA-04 automatizados. | — |
| 2 | ✅ Lista | Landing mobile first, reserva en 3 pasos con confirmación, SEO (title, description, Open Graph, JSON-LD `BarberShop`), accesibilidad básica y contraste AA probados. Probada a mano en vista de celular (375 px). | Medir Lighthouse (CA-08). |
| 3 | ✅ Lista; Google real pendiente de tus credenciales | Cancelar/reprogramar con enlace firmado y plazo configurable (CA-05), panel del barbero, proveedor `GoogleCalendar` probado con un cliente de Google simulado. | Ver reservas en un **calendario real de prueba**: requiere tus credenciales (pasos abajo). No se probó contra Google real. |
| 4 | ✅ Lista | Chatbot de flujo cerrado + simulador `/chat`, derivación tras 2 mensajes no entendidos con aviso al barbero (CA-06). Usa el mismo `BookingService` que la web. | — |
| 5 | ✅ Lista | Recordatorios 24 h / 2 h, re-corte (máx. 1 promocional cada 14 días), BAJA/ALTA, proceso programado cada 60 s, bitácora (CA-07). | — |
| 6 (opcional) | ⚠️ Parcial | Adaptador WhatsApp Cloud API apagado por defecto: webhook con verificación de firma, plantillas, ventana de 24 h; probado con transporte simulado. Evaluación de depósito Yape/Plin en `DECISIONES.md`. | Envío real de una plantilla a un número propio y tarifa de Perú verificada: requieren tu cuenta de Meta. |

## Criterios de aceptación

| ID | Estado | Cómo se verifica |
|---|---|---|
| CA-01 | ✅ | `CA01ReservaWebTest` + prueba manual en el navegador |
| CA-02 | ✅ | `CA02DobleReservaTest` (2 y 8 reservas simultáneas) |
| CA-03 | ✅ | `CA03EventoManualTest` + botón del panel |
| CA-04 | ✅ | `CA04NoventaMinutosTest`, `NinetyMinutesTest` |
| CA-05 | ✅ | `CA05GestionTest` |
| CA-06 | ✅ | `CA06ChatE2ETest` |
| CA-07 | ✅ | `Reminder24hTest`, `RecorteTest` |
| CA-08 | ⏳ Sin medir | Lighthouse necesita Chrome/Node, no disponibles al construir. Se cuidó: sin fuentes web ni frameworks, HTML+CSS+JS inicial < 120 KB sin comprimir (probado), gzip, SVG con tamaño fijo, contraste AA probado, etiquetas, foco visible, teclado. Medir en Chrome: DevTools → Lighthouse → Mobile. |
| CA-09 | ✅ | `python run.py` sin credenciales ni instalación |

## Estructura

```
run.py                    arranque (servidor + proceso de recordatorios)
config/negocio.json       datos ficticios del negocio (nombre, horario, servicios, FAQ…) — editable
app/availability.py       cálculo puro de disponibilidad (no depende de Google)
app/calendar_provider.py  interfaz CalendarProvider + FakeCalendar + GoogleCalendar
app/booking.py            reservar, cancelar, reprogramar, panel (lógica única para web y chat)
app/chatbot.py            máquina de estados del bot
app/reminders.py          recordatorios y re-corte
app/whatsapp.py           adaptador WhatsApp Cloud API (opcional)
app/server.py             API HTTP, páginas, seguridad
app/db.py                 esquema + SQLite (demo) o Postgres (DATABASE_URL) con el mismo código
app/tokens.py · templates.py · messaging.py · pages.py · config.py · timeutil.py · core.py
web/                      HTML, CSS, JS y SVG (sin build)
tests/                    pruebas (unittest)
tools/generar_og.py       genera la imagen Open Graph
render.yaml               despliegue en Render · requirements.txt: solo para la versión real
PLAN.md · DECISIONES.md
```

## API

| Método y ruta | Descripción |
|---|---|
| `GET /api/health` | Chequeo de salud (lo usa Render) |
| `GET /api/services` | Servicios activos |
| `GET /api/availability?service_id=&date=AAAA-MM-DD` | Horarios libres de un día |
| `GET /api/availability/days?service_id=&days=14` | Días con cantidad de cupos libres (extra) |
| `POST /api/appointments` | Crea reserva `{service_id, inicio, nombre, celular, email?, consentimiento: true}` |
| `GET /api/appointments/:token` | Detalle por token |
| `POST /api/appointments/:token/cancel` | Cancela |
| `POST /api/appointments/:token/reschedule` | Reprograma `{inicio}`; devuelve un token nuevo |
| `POST /api/admin/login` · `GET /api/admin/agenda?date=` | Panel (cookie de sesión) |
| `POST /api/admin/appointments/:id/attendance` | `{asistio: true/false}` |
| `POST /api/admin/blocks` · `DELETE /api/admin/blocks/:id` | Bloqueos |
| `POST /api/admin/reminders/run` · `GET /api/admin/bitacora` | Recordatorios y bitácora |
| `POST /api/chat/message` · `GET /api/chat/outbox` | Simulador (solo en modo demo) |
| `GET/POST /webhook/whatsapp` | WhatsApp (solo si `WHATSAPP_ENABLED=true`) |

Errores: `{"error": {"code": "...", "message": "texto para el cliente"}}` (409 `horario_no_disponible`,
409 `fuera_de_plazo`, 404 `enlace_invalido`, 429 `demasiadas_solicitudes`…).

## Publicar en Render (demo pública)

El repositorio trae [render.yaml](render.yaml): publica la **misma demo ficticia** (calendario y
WhatsApp simulados) en el plan gratis de Render.

1. Sube esta carpeta a un repositorio de GitHub (puede ser privado). `.env` y `data/` no se suben.
2. En https://dashboard.render.com → **New → Blueprint** → conecta GitHub y elige el repositorio.
   Render lee `render.yaml`; confirma con **Apply**. El primer despliegue toma 1 o 2 minutos.
3. Abre la URL que te da Render (algo como `https://cobre-barber-demo.onrender.com`).
4. Clave del panel `/admin` (usuario `marco`): en Render → el servicio → **Environment** →
   `ADMIN_PASSWORD` (Render la generó). Puedes cambiarla ahí; el servicio se reinicia solo.

Cómo se comporta en el plan gratis:

- Se **duerme** tras unos 15 minutos sin visitas; la siguiente visita tarda cerca de un minuto en abrir.
  Antes de mostrarla a alguien, ábrela tú primero.
- Cada arranque **borra y recrea** los datos de ejemplo (fechas al día; las reservas de prueba de los
  visitantes desaparecen).
- Los buscadores no la indexan (`noindex`), porque el negocio es inventado.
- Para un dominio propio: Render → Settings → Custom Domains, y define `BASE_URL=https://tu-dominio`.

Variables que reconoce además de las de `.env.example`: `RENDER_EXTERNAL_URL` (la pone Render),
`PROXY_HOPS` (proxies de confianza delante; Render: 1), `NOINDEX`, `HOST`, `PORT`.

## Versión real: Postgres (Neon) + Google Calendar + WhatsApp

Con las variables de abajo, el **mismo servicio de Render** deja de ser demo: guarda los datos en
Postgres, crea las citas en tu Google Calendar y el bot responde por WhatsApp. El negocio sigue siendo
el ficticio (para probar con **tus** cuentas). Los valores secretos se escriben **solo** en
Render → el servicio → **Environment** (nunca en el repositorio). Cada vez que guardes, Render reinicia.

Hazlo en dos pasos y comprueba cada uno antes de seguir.

### Paso 1 — Base de datos y calendario (juntos)

Juntos, para que los datos de ejemplo de la demo no queden guardados en Postgres.

**Neon (Postgres gratis)**

1. Crea una cuenta en https://neon.tech → **New project**. Región: la más cercana a tu servicio de
   Render (si Render está en Oregón, elige *AWS US West 2 (Oregon)*).
2. En **Connect**, desactiva *Connection pooling* y copia la cadena `postgresql://…?sslmode=require`.
   (Sin pooling: con pocas visitas sobra, y evita problemas con consultas preparadas.)

**Google Calendar (cuenta de servicio)** — usa tu Gmail personal: las cuentas de universidad o empresa
suelen tener bloqueada la creación de claves.

1. https://console.cloud.google.com → crea un proyecto → *APIs y servicios* → **Habilitar** "Google Calendar API".
2. *IAM y administración* → **Cuentas de servicio** → *Crear*. Entra a la cuenta → *Claves* →
   *Agregar clave* → **JSON**. Se descarga un archivo: guárdalo fuera del repositorio.
3. En https://calendar.google.com crea un calendario nuevo (por ejemplo, "Cobre pruebas") →
   *Configuración y uso compartido* → *Compartir con personas específicas* → agrega el **email de la
   cuenta de servicio** (termina en `iam.gserviceaccount.com`) con **"Hacer cambios en eventos"**.
4. En esa misma página, sección *Integrar el calendario*, copia el **ID del calendario**.

**En Render → Environment**, agrega y guarda:

| Variable | Valor |
|---|---|
| `DATABASE_URL` | la cadena de Neon |
| `GOOGLE_SERVICE_ACCOUNT_JSON` | el contenido **completo** del archivo JSON (ábrelo con el Bloc de notas y pega todo) |
| `GOOGLE_CALENDAR_ID` | el ID del calendario |

Comprueba: en *Logs* debe decir `Calendario: google | … | Base de datos: postgres`. Haz una reserva en
la web y mira que aparezca el evento en tu calendario; crea un evento a mano y verás que ese horario
desaparece de la web. Desde este paso el simulador `/chat` se desactiva.

### Paso 2 — WhatsApp (número de prueba de Meta)

Meta da un **número de prueba gratis** que solo puede escribir a hasta 5 celulares que registres
(el tuyo). No necesitas verificar un negocio para esto.

1. https://developers.facebook.com → *Mis apps* → **Crear app** → caso de uso *Conectar con clientes
   a través de WhatsApp* → sigue el asistente (crea o elige una cuenta comercial).
2. *WhatsApp* → **Configuración de la API**: anota el **número de prueba** y su **Phone number ID**.
   En *Para*, agrega **tu celular** y confírmalo con el código que te llega.
3. **Token**: el que aparece ahí vence en 24 h. Para uno que no vence: *Configuración del negocio* →
   *Usuarios del sistema* → crea uno (Admin) → *Agregar activos* (tu app) → **Generar token** con los
   permisos `whatsapp_business_messaging` y `whatsapp_business_management`.
4. *Configuración de la app* → *Básica* → **Clave secreta de la app** (para verificar la firma del webhook).
5. Inventa una frase para el **token de verificación** (por ejemplo, `cobre-verifica-2026`).
6. **En Render → Environment**, agrega y guarda (espera a que diga *Live*):

| Variable | Valor |
|---|---|
| `WHATSAPP_ENABLED` | `true` |
| `WHATSAPP_TOKEN` | el token del paso 3 |
| `WHATSAPP_PHONE_NUMBER_ID` | el Phone number ID |
| `WHATSAPP_APP_SECRET` | la clave secreta de la app |
| `WHATSAPP_VERIFY_TOKEN` | la frase del paso 5 |
| `WHATSAPP_PUBLIC_NUMBER` | el número de prueba, solo dígitos con código de país (botón de la web) |

7. En Meta → *WhatsApp* → **Configuración** → *Webhook* → *Editar*: URL de devolución
   `https://cobre-barber-demo.onrender.com/webhook/whatsapp` y el token de verificación del paso 5 →
   **Verificar y guardar**. Luego, en *Campos del webhook*, suscríbete a **messages**.
8. Desde tu celular escribe "hola" al número de prueba: responde el bot.

**Plantillas.** Las respuestas del bot dentro de una conversación son texto libre y funcionan de
inmediato. La confirmación de una reserva **hecha en la web**, los recordatorios y el re-corte son
mensajes que inicia el negocio: Meta exige **plantillas aprobadas**. Créalas en *WhatsApp Manager* →
*Plantillas de mensajes* (idioma *Spanish* `es`, cuerpo = texto de `app/templates.py` con `{{1}}`,
`{{2}}`… en este orden). Mientras no estén aprobadas, la reserva se guarda igual y el error de Meta
queda en *Logs*.

| Plantilla | Categoría | Variables en orden |
|---|---|---|
| `confirmacion_reserva` | Utilidad | nombre, negocio, servicio, fecha, hora, enlace |
| `recordatorio_24h` | Utilidad | nombre, fecha, hora, servicio |
| `recordatorio_2h` | Utilidad | nombre, negocio, hora, direccion |
| `cancelacion` | Utilidad | nombre, fecha, hora |
| `recorte` | Marketing | nombre, dias |

Revisa la tarifa vigente de Meta para Perú antes de enviar plantillas a clientes reales.

### Mantenerlo despierto (plan gratis)

Render gratis se duerme tras ~15 min sin visitas: mientras duerme no corren los recordatorios y el
primer mensaje de WhatsApp tarda en responder. Solución gratis: en https://cron-job.org crea una
tarea que abra `https://cobre-barber-demo.onrender.com/api/health` **cada 10 minutos**. Un servicio
despierto todo el mes cabe en las 750 h gratis de Render.

### Local con Google (opcional)

`pip install -r requirements.txt` y en `.env`: `GOOGLE_SERVICE_ACCOUNT_FILE=ruta/al/archivo.json` y
`GOOGLE_CALENDAR_ID=…`. Alcances usados: `calendar.events` y `calendar.freebusy`. Cada reserva crea un
evento "Servicio - Nombre" con el celular en la descripción.

### Protecciones del modo real

- Los **números inventados** (clientes de ejemplo y el del negocio ficticio) nunca reciben WhatsApp real:
  podrían ser de personas reales. El botón de la web solo enlaza a `WHATSAPP_PUBLIC_NUMBER`.
- Si Meta rechaza un mensaje, la reserva igual queda confirmada en la web y el error va a *Logs*.
- `--reset` no toca Postgres; el bloqueo de doble reserva usa un candado de Postgres equivalente al de SQLite.

## Seguridad y privacidad

- Secretos solo en variables de entorno (`.env` está en `.gitignore`). Sin `APP_SECRET`, se genera uno en `data/.secret`.
- Enlaces de gestión firmados con HMAC-SHA256 y con vencimiento; el anterior deja de servir al reprogramar.
- Límite de solicitudes por IP (reservas 10/min, login 5/min, chat 60/min, API 240/min).
- Validación de todas las entradas; cuerpo máximo 16 KB; CORS cerrado (solo `ALLOWED_ORIGINS`);
  POST/DELETE de otros orígenes rechazados; cabeceras CSP, `nosniff`, `X-Frame-Options`, `Referrer-Policy: no-referrer`.
- Registros sin datos sensibles: celulares enmascarados y sin query strings (tokens).
- Consentimiento obligatorio para reservar, política de privacidad de ejemplo, BAJA/ALTA.
  **Validar con un profesional (Ley N.º 29733) antes de usar con clientes reales.**
- El login del panel es de demo. En público (Render) el panel queda cerrado si no se define
  `ADMIN_PASSWORD`, la cookie va con `Secure` y se envía HSTS.

## Datos para métricas de un piloto (sección 11)

No hay tablero de métricas en la demo, pero los datos quedan en `data/demo.db`. Ejemplos:

```sql
-- No-shows del último mes
SELECT ROUND(100.0 * SUM(estado = 'no_asistio') / COUNT(*), 1) FROM appointments
WHERE estado IN ('asistio', 'no_asistio') AND inicio >= date('now', '-30 day');
-- Reservas por canal
SELECT canal, COUNT(*) FROM appointments WHERE estado != 'cancelada' GROUP BY canal;
-- Mensajes de re-corte enviados
SELECT COUNT(*) FROM reminders_log WHERE tipo = 'recorte' AND estado = 'enviado';
```

La ocupación semanal sale de comparar las citas activas con los cupos del horario (79 por semana).
