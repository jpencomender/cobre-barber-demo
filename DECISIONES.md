# DECISIONES

Decisiones tomadas donde el brief no especificaba algo, o donde se apartó de lo sugerido.
Regla seguida: elegir la opción más simple, anotarla aquí y continuar.

## Generales

| # | Decisión | Motivo |
|---|---|---|
| D-01 | **Stack: Python 3.11+ solo con librería estándar** (http.server, sqlite3, hmac, unittest) en vez de Node.js + TypeScript. | El brief permite cambiar el stack si se justifica. En el equipo de desarrollo no hay Node.js instalado y sí Python 3.13. Sin dependencias, la demo arranca con `python run.py` (CA-09) sin `npm install` ni compilación. La lógica está separada en módulos (disponibilidad pura, interfaz de calendario, servicio de reservas) para portarla a Node/TS si se adapta a un negocio real. |
| D-02 | Frontend en HTML + CSS + JavaScript sin framework ni build. | Opción más ligera permitida por el brief; carga rápida en 4G. |
| D-03 | Base de datos **SQLite** (archivo `data/demo.db`). | Sin servidor que instalar. Las transacciones `BEGIN IMMEDIATE` dan el bloqueo de escritura necesario contra la doble reserva (RF-05). |
| D-04 | Zona horaria con **desfase fijo UTC-05:00** en lugar de la base tzdata. | Lima no tiene horario de verano; Windows no trae tzdata y así no se agrega una dependencia. Todas las fechas se guardan en ISO 8601 con `-05:00`. |
| D-05 | Los datos del negocio viven en `config/negocio.json`; el HTML se rellena desde ahí al servirlo. | El brief pide que el nombre sea editable en un archivo de configuración. Servicios, barberos y horario se copian a la base al crearla (`python run.py --reset` para recargarlos). |

## Reservas y disponibilidad

| # | Decisión | Motivo |
|---|---|---|
| D-10 | `hora_fin` del horario es la **hora de inicio del último cupo**. | Es la única lectura que cuadra con el brief: lunes 9:00–19:50 = 14 cupos y martes a sábado 9:30–19:30 = 13 cupos (79 por semana). |
| D-11 | Un cupo está libre si nada se cruza con sus **45 min de servicio**; los 5 min de margen pueden estar ocupados. | Un evento que termina dentro del margen no debería anular el cupo siguiente. |
| D-12 | Una cita de 90 min dura 90 min en el calendario (no 95). | Ocupa igual los dos cupos (el segundo empieza a los 50 min). |
| D-13 | "Ocupado" = free/busy del calendario **+** citas activas de la base **+** bloqueos del panel. | Si el calendario tarda en reflejar un evento, la base evita igual el cruce. Los bloqueos del panel se guardan solo en la base (`blocked_slots`). |
| D-14 | Doble reserva: candado en el proceso + transacción `BEGIN IMMEDIATE` + nueva consulta free/busy dentro de la transacción + índice único parcial `(barber_id, inicio) WHERE estado='reservada'`. Si el calendario falla, se revierte todo. | Tres barreras independientes (RF-05, CA-02). |
| D-15 | Al reprogramar, el propio evento de la cita se descuenta del free/busy comparando inicio y fin exactos. | La consulta free/busy de Google no devuelve ids de evento. |
| D-16 | Estados guardados sin tilde: `reservada`, `cancelada`, `asistio`, `no_asistio`. | Evita problemas de codificación en consultas; en pantalla se muestran con tilde. |
| D-17 | El token de gestión es HMAC-SHA256 (no JWT), vence a la hora de inicio de la cita y se guarda en la cita. Al reprogramar se emite uno nuevo y el anterior deja de servir. | Firmado y con vencimiento (RF-06) sin dependencias. |
| D-18 | Celular: solo celulares peruanos (9 dígitos que empiezan con 9), guardados como `+519XXXXXXXX`. | El negocio es local y el celular es la identidad del cliente en el chat. |
| D-19 | Calendario Fake en memoria: al arrancar se reconstruye desde la base y se agregan dos eventos "manuales" de ejemplo (mañana 16:00–17:00 y pasado mañana 11:00–12:00). | El brief pide un Fake en memoria; así un reinicio no pierde las citas y se ve en la demo que los eventos manuales bloquean cupos (RF-10). |
| D-20 | Clientes de ejemplo con celulares `+51 900 000 101/102/103` (prefijo del número ficticio del negocio) y nombres claramente inventados ("Luis Prueba", "Carla Ejemplo", "Diego Demo"). | Sección 0 del brief: ningún dato real. |

## Sitio web

| # | Decisión | Motivo |
|---|---|---|
| D-30 | En modo demo, "Escribir por WhatsApp" abre el **simulador de chat** (`/chat`), no `wa.me`. Con WhatsApp activado apunta a `https://wa.me/<numero>`. | El número del brief es ficticio; un enlace a WhatsApp real podría llegar a un número de otra persona. |
| D-31 | En modo demo Instagram se muestra como texto ("cuenta ficticia"), sin enlace, y el JSON-LD no lleva `sameAs`. | Mismo motivo: no enlazar a una cuenta que podría existir. |
| D-32 | Galería y mapa son SVG dibujados a mano; la imagen Open Graph (`og.png`) se genera con `tools/generar_og.py` sin librerías. | Sin fotos de personas reales; imágenes livianas. |
| D-33 | Tipografía del sistema (sin fuentes web) y sin frameworks CSS. | Carga rápida en 4G. |
| D-34 | El flujo de reserva es un `<dialog>` nativo con 3 pasos + confirmación. Los horarios se refrescan cada 20 s mientras el cliente elige y otra vez si el servidor responde 409. | "Disponibilidad en tiempo real" sin WebSockets. |
| D-35 | El contraste AA se verifica con una prueba automática sobre la paleta (`tests/test_fase2_web.py`). **Lighthouse no se ejecutó**: requiere Node.js/Chrome DevTools, que no están en el equipo de desarrollo (ver README). | CA-08 queda pendiente de medición manual. |

## Gestión, panel y Google Calendar

| # | Decisión | Motivo |
|---|---|---|
| D-40 | El plazo de cambios se compara con "ahora ≤ inicio − N horas" (justo en el límite sí se permite). | Regla simple y predecible. |
| D-41 | El panel puede cancelar sin respetar el plazo del cliente (el barbero manda). Marcar asistencia solo se permite para citas de hoy o anteriores. | Evita marcar no-shows por adelantado. |
| D-42 | Login del panel: un solo usuario de demo por variables de entorno (`ADMIN_USER`/`ADMIN_PASSWORD`), cookie firmada `HttpOnly; SameSite=Strict` de 12 h y máximo 5 intentos por minuto por IP. | "Login simple de demo" del brief. No apto para producción sin cambiar la clave y servir por HTTPS. |
| D-43 | Google Calendar con **cuenta de servicio** y el calendario compartido con ella ("Hacer cambios en eventos"); alcances `calendar.events` y `calendar.freebusy`. Las librerías de Google van en `requirements.txt` (solo para la versión real). | Alcance mínimo; sin pantalla de OAuth para el barbero. La demo sigue sin dependencias. |
| D-44 | Los bloqueos del panel se guardan solo en la base, no se crean en Google Calendar. | Opción más simple; el barbero puede bloquear también creando un evento en su calendario. |
| D-45 | El servidor reinicia el estado de cada solicitud en conexiones keep-alive, vacía el cuerpo de las solicitudes que rechaza antes de leerlo y acepta cuerpos *chunked*. | Bug encontrado en la prueba manual: en una misma conexión, un POST reutilizaba el cuerpo del POST anterior (login) y dejaba su propio cuerpo sin leer. Cubierto por `KeepAliveTest`. |

## Chatbot

| # | Decisión | Motivo |
|---|---|---|
| D-50 | El bot entiende: número de opción, el texto de la opción (botones) o una coincidencia única dentro de las opciones, y palabras clave simples (precio, horario, yape, cambiar…). Nada más. | "Flujo cerrado, no inventa respuestas". |
| D-51 | El cliente se identifica por su celular (el del canal). La sesión de conversación se guarda en `chat_sessions` y caduca a las 24 h. | Coincide con la ventana de 24 h de WhatsApp. |
| D-52 | Cliente nuevo por chat: se le pide solo el nombre; el consentimiento se informa en el resumen ("al confirmar aceptas…", con enlace a la política) y se registra al confirmar. | Pedir solo los datos necesarios (Ley 29733) sin alargar la conversación. |
| D-53 | Tras derivar a una persona, el bot queda en modo "humano": solo responde cómo volver al menú. "Hola" no lo saca de ese modo; "menú" sí. El aviso al barbero se registra en `derivaciones` y como mensaje al número del negocio. | Evita que el bot interrumpa la conversación con el barbero. |
| D-54 | Las horas se muestran de 8 en 8 con "Ver más horarios" y "Otro día"; los días, los 6 próximos con cupos. | "Lista corta". |
| D-55 | `BAJA` detiene recordatorios y re-corte; `ALTA` los reactiva. | Respetar la baja (Ley 29733) y permitir volver. |
| D-56 | El simulador (`/api/chat/*`) solo existe en modo demo: permite escribir como cualquier número y leer su bitácora, algo inaceptable con datos reales. | Privacidad. |

## Recordatorios y re-corte

| # | Decisión | Motivo |
|---|---|---|
| D-60 | Proceso programado = hilo dentro del servidor que revisa cada 60 s (`REMINDERS_INTERVAL_SEC`). El panel tiene un botón para ejecutarlo al instante. | Sin cron ni cola externos; suficiente para un solo local. |
| D-61 | "Una sola vez": se inserta primero la fila en `reminders_log` con `INSERT OR IGNORE` sobre el índice único `(appointment_id, tipo)` y solo quien la insertó envía. Un envío fallido queda como `fallido` y no se reintenta solo. | Idempotente aunque corran dos procesos a la vez (probado). |
| D-62 | Recordatorio de 24 h: solo si la cita es "mañana" (el texto dice "mañana") y se reservó con más de 24 h de anticipación. Si se reservó para dentro de unas horas, basta la confirmación y el de 2 h. | Evitar mensajes redundantes y un "mañana" falso. |
| D-63 | Al reprogramar se borran los registros de 24 h y 2 h de esa cita para que se envíen para la nueva hora. | La cita es "otra" en el tiempo. |
| D-64 | Re-corte: cuenta desde la última visita atendida (`asistio`, o `reservada` ya pasada si el barbero no marcó asistencia); `no_asistio` no cuenta. Una vez por última visita, máximo uno cada 14 días, y solo entre 9:00 y 20:00. | Es un mensaje de marketing: horario razonable y sin insistir. |
| D-65 | `BAJA` detiene **todos** los mensajes automáticos (recordatorios y re-corte); la confirmación de una reserva que el cliente acaba de hacer sí se envía. | El campo se llama `baja_recordatorios`; ante la duda, la opción que más protege al titular. |
| D-66 | Tras un recordatorio de 24 h el bot espera "1" (confirmar) o "2" (reprogramar); tras un re-corte, "1" abre la reserva. | Sección 8 del brief. |

## WhatsApp (fase 6, opcional)

| # | Decisión | Motivo |
|---|---|---|
| D-70 | Adaptador apagado por defecto. Con `WHATSAPP_ENABLED=true` + token + id de número se usa `WhatsAppMessenger`; sin token, sigue el envío simulado. | Ningún envío real sin configuración explícita. |
| D-71 | Las respuestas del bot por WhatsApp van como **texto con opciones numeradas** (no botones interactivos). | Opción más simple; funciona igual para listas largas (horarios). Los botones/listas de Meta pueden agregarse después. |
| D-72 | Confirmación y cancelación: texto libre si el cliente escribió en las últimas 24 h; si no, plantilla. Recordatorios (utilidad) y re-corte (marketing) **siempre** como plantilla. | Reglas de la ventana de 24 h y costos por plantilla (sección 7.4). |
| D-73 | El aviso al barbero cuando el bot deriva queda en la bitácora y en `derivaciones`, pero no se envía por la API de WhatsApp. | El número que envía es el del propio negocio; enviar a un celular personal del barbero requiere otra decisión (y otro número). |
| D-74 | No se verificó la tarifa vigente de Meta para Perú ni se envió una plantilla real. | Requiere la cuenta de Meta del negocio; queda como paso del piloto. |

## Evaluación: depósito por Yape o Plin (fase 6)

No implementado (los cobros en línea están fuera de alcance en la v1). Opciones para el piloto,
**a validar con el dueño y con información vigente de cada proveedor**:

1. **Depósito manual (sin integración)**: al reservar, el bot muestra el número Yape/Plin del negocio y
   el monto del depósito; la cita queda "pendiente de depósito" y el barbero la confirma en el panel al
   ver el pago en su app. Costo cero, pero suma trabajo manual y no evita capturas falsas.
2. **Pasarela de pagos que acepte Yape u otras billeteras**: confirmación automática por webhook.
   Hay que verificar disponibilidad para negocios pequeños, comisiones y tiempos de abono vigentes.
3. **No cobrar depósito y medir primero**: usar los recordatorios y el marcado de asistencia para medir
   el porcentaje real de no-shows antes de agregar fricción al cliente.

Recomendación: empezar por la opción 3 durante el piloto; si los no-shows siguen altos, probar la 1
solo para el servicio de 90 min (el de mayor pérdida por cupo).

## Publicación de la demo en Render

| # | Decisión | Motivo |
|---|---|---|
| D-80 | Hosting: **Render, plan gratis**, con `render.yaml` (Blueprint). Sin build: `python run.py --reset`. | Lo eligió el usuario. Sin dependencias externas, no hay nada que instalar en el build. |
| D-81 | Cada arranque recrea la base de demo (`--reset`). En el plan gratis el disco no se conserva y el servicio se duerme tras unos 15 min sin visitas (la primera visita después tarda en despertar). | Para una demo es una ventaja: las fechas de ejemplo quedan al día y los datos que escriban los visitantes se borran solos. Para un piloto real haría falta un disco persistente (plan pago) o una base externa. |
| D-82 | Se detecta Render con la variable `RENDER`: escucha en `0.0.0.0`, usa `PORT` y toma la URL pública de `RENDER_EXTERNAL_URL` (canonical, Open Graph, enlaces de gestión). `BASE_URL` sigue teniendo prioridad (dominio propio). | Configuración automática, sin tener que copiar la URL a mano. |
| D-83 | Detrás del proxy, la IP del visitante para el límite de solicitudes se toma de `X-Forwarded-For` contando `PROXY_HOPS` entradas **desde la derecha** (Render: 1). Localmente se ignora esa cabecera. | Si no, todos los visitantes compartirían la IP del proxy (y el límite); las entradas de la izquierda las escribe el cliente y se pueden falsificar. **Verificar** en los registros de Render que aparezcan IPs distintas por visitante; si se ve siempre la misma, ajustar `PROXY_HOPS`. |
| D-84 | En público: cookie del panel con `Secure`, cabecera HSTS y `noindex` (cabecera `X-Robots-Tag` y `robots.txt` con `Disallow: /`). | El sitio va por HTTPS y es un negocio inventado: no debe aparecer en Google como si fuera real. |
| D-85 | En público, sin `ADMIN_PASSWORD` el panel queda **cerrado** (no se acepta `demo1234`). `render.yaml` genera una clave aleatoria; se consulta en Render → Environment. | La clave de demo está escrita en el README: en internet cualquiera podría entrar. |
| D-86 | El formulario pide usar un nombre y un número inventados. El simulador de chat sigue abierto en la demo pública. | Los visitantes podrían escribir datos reales; el simulador muestra los mensajes de cualquier número que se escriba. Los datos se borran al reiniciar (D-81). |

## Versión real: Postgres, Google Calendar y WhatsApp (prueba con cuentas propias)

| # | Decisión | Motivo |
|---|---|---|
| D-90 | Base de datos externa gratis: **Postgres en Neon** mediante `DATABASE_URL`. SQLite sigue siendo el motor por defecto (demo local y pruebas). | Lo eligió el usuario en vez de pagar un disco en Render: en el plan gratis el disco se borra al reiniciar. |
| D-91 | Un solo código de consultas para los dos motores: un adaptador (`PgConnection` en `app/db.py`) traduce `?`→`%s`, `INSERT OR IGNORE`→`ON CONFLICT DO NOTHING`, agrega `RETURNING id` para `lastrowid` y entrega filas que se usan como `sqlite3.Row`. | Cambio acotado (unas 80 consultas, sin funciones propias de SQLite) en vez de reescribir la capa de datos; las mismas pruebas validan ambos motores. |
| D-92 | El equivalente de `BEGIN IMMEDIATE` en Postgres es `pg_advisory_xact_lock`: una transacción de escritura a la vez, con el índice único parcial como última barrera. | Mantiene la misma garantía contra la doble reserva (CA-02 pasa también con Postgres, 8 reservas simultáneas). |
| D-93 | Conexión **directa** a Neon (sin pooling), una por hilo; se reabre si Neon la cerró por inactividad y el proceso de recordatorios abre una nueva en cada vuelta. | Con pocas visitas no hace falta pool; el pooler en modo transacción complica las consultas preparadas de psycopg. |
| D-94 | `--reset` nunca borra una base Postgres. | Ahí hay datos reales; el `startCommand` de Render puede seguir igual. |
| D-95 | Credenciales de Google como **contenido** en `GOOGLE_SERVICE_ACCOUNT_JSON` (además del archivo para uso local). | En Render es más simple pegar el JSON en Environment que subir un archivo secreto. |
| D-96 | Los números inventados (clientes de ejemplo y el del negocio ficticio) **nunca** reciben WhatsApp real; quedan solo en la bitácora. | En Perú un número como 900 000 101 podría pertenecer a una persona real. |
| D-97 | Lo "ficticio" depende de `"ficticio": true` en `config/negocio.json`, no del modo demo: el Instagram sigue sin enlace y el botón de WhatsApp solo apunta a `WHATSAPP_PUBLIC_NUMBER` (o a nada). | Al salir del modo demo, el sitio enlazaba a `wa.me/51900000000` y a una cuenta de Instagram que podría ser de otra persona. |
| D-98 | Si Meta rechaza la confirmación (p. ej. plantilla aún no aprobada), la reserva sigue confirmada y el error (con el detalle de Meta, sin el token) va a los registros. | Antes la web respondía con error aunque la cita ya estaba guardada: el cliente creería que no reservó. |
| D-99 | En las plantillas de Meta, si la variable de hora va seguida de un punto, se envía sin el punto final de "p. m.". | Meta arma el texto: "a las {{5}}." daría "p. m..". |
| D-100 | Para mantener despierto el plan gratis: un ping externo gratis (cron-job.org) a `/api/health` cada 10 min. | Dormido no corren los recordatorios y el bot tarda en responder. Un servicio todo el mes cabe en las 750 h gratis. |
| D-101 | Las pruebas con Postgres se corrieron localmente con los binarios portátiles oficiales de PostgreSQL 17 (`TEST_DATABASE_URL`). No se probó contra Neon, Google ni Meta reales. | Requieren las cuentas del usuario. |
