# Prospector: investigar y calificar empresas

Un agente de IA que **encuentra** empresas de un nicho, las investiga en la web y las
puntúa como posibles clientes según **tu** perfil de cliente ideal, para saber a quién
ofrecer servicios de automatización con IA y por dónde empezar.

Está hecho sobre la API de Claude. La búsqueda y el razonamiento son **piezas separadas
e intercambiables**, así que funciona con lo que tu pasarela permita de verdad:

- **Búsqueda**: un modelo con acceso a Google trae datos actuales con sus fuentes
  (Gemini con Google Search, o la herramienta `web_search` de Claude).
- **Razonamiento y puntuación**: los hace Claude.

**Paso 0 · Descubrir** *(opcional)*: le das un nicho («agencias de selección en
Barcelona») y encuentra empresas reales que pueden encajar con tu perfil. Es barato y
abarca mucho.

Después, para cada empresa:

1. **Investigar**: Claude busca en la web qué hace la empresa, su tamaño, su madurez
   tecnológica, señales de contratación o crecimiento y trabajo manual que valga la
   pena automatizar.
2. **Calificar**: Claude compara esa investigación con tu perfil y devuelve un
   veredicto ordenado: puntuación de encaje, nivel (A/B/C/descartada), problemas y
   cómo los resolvería un agente, señales de compra, alertas y un ángulo de contacto.

## Instalación

```bash
cd prospector-agent
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env     # y edita .env, ver abajo
```

Funciona con **cualquiera** de las dos pasarelas. Las dos usan el SDK oficial de
Anthropic: una pasarela es solo otra `base_url`, porque LiteLLM sirve el mismo
`/v1/messages` que habla el SDK.

**Opción A · LiteLLM** (no hacen falta créditos de Anthropic). En `.env`:

```bash
ANTHROPIC_BASE_URL=https://aigate.i2cat.net
ANTHROPIC_API_KEY=<tu clave virtual de LiteLLM>   # NO una clave sk-ant-...
PROSPECT_MODEL=claude-sonnet-5-5                  # el nombre del modelo en LiteLLM
SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt  # Cloudflare firma el TLS de la pasarela
SEARCH_BACKEND=gemini                             # ver «Cómo funciona la búsqueda»
SEARCH_MODEL=gemini-3.8-flash
```

**Opción B · Anthropic directo.** Deja `ANTHROPIC_BASE_URL` sin poner y usa una clave
`sk-ant-...` de verdad (la cuenta necesita créditos).

### Después, comprueba la pasarela

```bash
python scripts/check_setup.py
```

**Ejecútalo antes que nada.** Lista los modelos que sirve tu pasarela y prueba las tres
cosas que necesita el agente: razonamiento adaptativo, salida estructurada y la
herramienta `web_search`. Una pasarela puede servir bien los mensajes normales y tirar
en silencio las herramientas del servidor; esto te dice qué funciona *antes* de gastar
en una investigación para descubrirlo.

## Uso

Todo se hace desde el panel en el navegador: ver las empresas guardadas, filtrarlas y
lanzar investigaciones nuevas viendo cómo avanzan.

```bash
python run_server.py          # y abre http://127.0.0.1:8000
```

En esta máquina el panel corre como el servicio de usuario `prospector-web`, en
http://127.0.0.1:8082 (`systemctl --user restart prospector-web` tras cambiar código).

Las empresas se guardan en una base SQLite (`prospector.db`), así que las
investigaciones se acumulan. Desde el panel puedes **descubrir un nicho** (encontrar
empresas reales e investigar y calificar cada una) o **calificar empresas concretas**
por su nombre.

**¿No sabes por dónde empezar?** Escribe una ciudad en *Sugerir nichos* y el agente
propone nichos buscables según la economía de esa ciudad y tu perfil (por ejemplo,
para Valencia: transitarios junto al puerto, exportadores de cítricos, el clúster
cerámico de Castellón). Pulsa uno para cargarlo en el descubrimiento. Es una sola
llamada rápida, sin búsqueda web, así que es barata e instantánea; el trabajo con
empresas reales llega después, al descubrir el nicho.

**Consejo de gasto:** descubrir son unas 2 llamadas en total, pero calificar son unas 2
llamadas *por empresa*, así que una tanda grande suma. Empieza con pocas empresas para
comprobar el nicho antes de ampliarlo.

Si tienes un `results.json` de una versión anterior, pásalo a la base una vez:

```bash
python scripts/import_results.py
```

El panel se organiza por lo que investigas. Cada sección es una lista con filtros, y
cada elemento se abre con todo lo que saben de él las demás secciones y botones para
seguir investigándolo. La dirección dice dónde estás (`#nichos/18/ofertas`,
`#software/visualtrans`), así que el botón de volver del navegador funciona.

- **Dolores**: el centro de la aplicación; ver [Dolores](#dolores).
- **Nichos**: cada nicho con lo avanzada que va cada investigación: empresas con buen
  encaje y teléfonos, ofertas de empleo, problemas, programa principal y guía de
  llamada. *Nicho nuevo* busca empresas para un nicho nuevo (o sugiere nichos para una
  ciudad). Al abrir un nicho se ve una franja de cobertura (qué se sabe y qué falta) y
  sus pestañas: empresas y las búsquedas que las encontraron, señales de webs y
  reseñas, ofertas, dolores, software y guía. Sus botones buscan más empresas, leen
  webs y reseñas, buscan teléfonos, analizan ofertas e investigan los dolores del
  sector. El nombre se cambia pulsándolo (si pones el de otro nicho, se unen).
- **Empresas**: cada empresa una sola vez, de todos los nichos, con filtros por nicho,
  nivel, teléfono y señales. Marca varias para leer su web y sus reseñas de Google. Una
  empresa se abre en el panel lateral con sus dolores, sus señales y una frase para
  abrir la llamada, los programas que usa y las ofertas que ha publicado. *Investigar
  empresas concretas* califica empresas por su nombre (volver a investigar una guarda
  también la ficha anterior; *A fondo* es una pasada más profunda, lenta y cara).
- **Ofertas**: cada oferta de empleo leída, de todos los nichos, con las tareas que
  podría hacer un agente. *Buscar ofertas* lee más para un nicho.
- **Software**: cada programa que ha nombrado la investigación: quién lo usa, qué
  ofertas lo piden y qué dicen sus páginas que hace y que no hace. *Investigar* lee sus
  páginas (y, si quieres, búsquedas de pago); lo que hace cuenta entonces en todos los
  nichos que lo usan, como «ya lo anuncia» en sus tareas. Se pueden añadir a mano.
- **Llamadas**: llamar, nicho a nicho: empresas y números junto a la guía de llamada y
  la hoja de problemas. Las guías son ficheros JSON en `prospector/guides/`.
  **El envío de correos está archivado:** redactar y enviar devuelven 410 y la cola
  automática no arranca, aunque el código y el historial de envíos siguen. Para
  recuperarlo, pon `EMAIL_OUTREACH_ENABLED=1` en `.env` y vuelve a mostrar las vistas
  Pendientes y Bloqueadas en `prospector/static/index.html`.

Las investigaciones corren en segundo plano, una cada vez (`tasks.py`); la pastilla de
la barra de pestañas la muestra y, al pulsarla, enseña su registro. Las búsquedas de
empresas van rellenando la lista según termina cada empresa. Hay tema claro y oscuro.

### Dolores

Un **dolor** es un trabajo concreto que alguien hace a mano en la oficina y que un
agente podría asumir: qué llega, qué se hace a mano y en qué programa termina. Cada
nicho tiene un catálogo corto de dolores, cada uno con su escena, la pregunta para la
llamada y la pregunta para quien usa un programa que ya dice hacerlo.

Todo lo que investiga el prospector es **prueba** de un dolor:

| Prueba | De dónde sale | Peso |
|---|---|---|
| Llamada | Lo que te contestaron: «les pasa», «ya lo tienen resuelto», «no lo sabe» | La más fuerte |
| Su web, reseña de Google | `signals.py`, con la cita comprobada | Prueba propia |
| Oferta de empleo | Una oferta de esa empresa, o del sector | Propia si es suya |
| Lo supone la investigación | La investigación de la empresa (`agent.py`) | Solo una suposición |
| Página sobre su programa | Páginas que dicen que se hace a mano | Del sector |
| Ya lo anuncia | La página de un programa que dice hacerlo | En contra |

En cada empresa, un dolor está **confirmado** o **descartado** según la última llamada
(«no lo sabe» no cambia nada), **con pruebas** si hay una cita de la propia empresa que
muestra el trabajo, y **supuesto** si solo lo supone la investigación. Una cita que solo
dice cómo les llega el trabajo (un formulario de contacto, «pídanos presupuesto») cuenta
como suposición: muestra el canal, no el trabajo a mano. Las pruebas de su web y sus
reseñas siguen a la última lectura, y las de Google se borran a los 30 días, como pide
Google. La escalera de cada dolor muestra un cuadrado por empresa con ese estado, y los
dolores se ordenan por lo probados que están.

Cómo se llenan:

- La hoja del sector (*Buscar dolores del sector* en un nicho) crea los primeros
  dolores con sus ofertas y programas. Cada suposición de la investigación va al
  dolor que más se le parece, si comparte alguna raíz de palabra con él.
- Cada tarea automatizable de cada oferta leída del sector es una prueba; si la oferta
  es de una empresa de tu lista (no de una ETT), es prueba propia de esa empresa.
- Lo demás espera como «pruebas sin ordenar» hasta pulsar *Ordenar pruebas*: un
  modelo barato (`PROSPECT_READER_MODEL`) pone cada prueba bajo un dolor, propone uno
  nuevo o la descarta si no es trabajo a mano. Si salen dolores nuevos y el catálogo
  pasa de 15, un modelo mejor (`PROSPECT_MODEL`) lo limpia: une los que son el mismo
  trabajo y archiva los vagos. Unir no pierde pruebas. Leer webs y reseñas, o buscar los
  dolores del sector, ordena al terminar (tope de 0,30 $).
- En la ficha de una empresa y en Llamadas se apunta lo que contestaron, dolor por
  dolor. En la ficha de un dolor se edita, se une con otro, se archiva, y una prueba
  mal puesta se quita con «no es esto».

El código está en `prospector/pain_map.py`; las tablas son `pains`, `evidence` y
`pain_meta`.

### Webs y reseñas de Google

`signals.py` lee la página de inicio de una empresa y hasta cinco páginas suyas que
más probablemente muestren cómo les llega el trabajo (contacto, pedidos, presupuestos,
área de clientes…) y, con `GOOGLE_PLACES_API_KEY` en `.env`, su ficha de Google Maps a
través de Places API (New): valoración, teléfono y las hasta cinco reseñas que devuelve
Google. El modelo elige señales de trabajo de oficina a mano, cada una con una cita
comprobada contra la página o la reseña, y escribe una frase para abrir la llamada. La
ficha tiene que ser claramente la empresa: la misma web, o un único resultado con el
mismo nombre.

Las condiciones de Google permiten guardar el contenido de Places 30 días como mucho:
al leerlas, las reseñas, la valoración y el teléfono más antiguos se descartan (solo se
queda el identificador de la ficha), y con ellos las señales sacadas de reseñas. Las
reseñas se muestran con su autor, como pide Google. Para conseguir una clave: consola
de Google Cloud → activar *Places API (New)* → crear una clave de API limitada a ella.

### Teléfonos

*Buscar teléfonos* en un nicho (`phones.py`) lee la web de cada empresa sin número y
guarda el que publica, mejor un fijo que un móvil y nunca uno marcado como fax. Es
gratis: no usa el modelo. Leer webs y reseñas también guarda el teléfono de la web si
la empresa no tenía. El número de la propia web se guarda para siempre y sale como
«✓ en su web». Si no hay, la lista de llamadas muestra el de Google Maps, marcado «de
Google Maps», mientras dure la lectura (30 días): ese no se guarda como contacto.

## Dolores del sector

Las empresas no publican sus problemas, así que `scripts/niche_pains.py` investiga el
**nicho**: qué piden hacer a mano sus ofertas de empleo, qué programas usa, qué hacen
ya esos programas y qué dicen los usuarios y la prensa del sector.

```bash
python scripts/niche_pains.py freight                      # 5 búsquedas de empleo nuevas
python scripts/niche_pains.py freight --job-terms 15 --ad-pages 3 --max-ads 200
python scripts/niche_pains.py freight --term "administrativo aduanas"
python scripts/niche_pains.py freight --url https://…      # una página que encontraste
python scripts/niche_pains.py freight --searches 2         # búsquedas de Google de pago
python scripts/niche_pains.py freight --max-ads 0          # solo rehacer la hoja
```

Cada pasada **suma** a las anteriores (guardadas en `pain_runs/`, fuera de git): piensa
búsquedas de empleo que aún no ha hecho y solo paga por leer lo nuevo. La hoja va a
`prospector/pains/<nicho>.json`.

- **Las ofertas** salen de Talent.com e Infoempleo, leídas directamente (se respeta
  robots.txt, una petición por segundo y sitio), así que no gastan búsquedas. InfoJobs
  y LinkedIn no lo permiten; pega lo que encuentres allí con `--url` solo si la página
  abre, o añade un portal en `job_ads.PORTALS`.
- **Las pruebas** las calcula el código: cada cita se comprueba contra su página y se
  descarta si no está. Tres fuentes distintas o más es «varias fuentes»; ninguna es
  «sin fuentes». Una oferta prueba que el trabajo existe, no que les moleste. Lo que
  dice un proveedor sobre los problemas del sector nunca cuenta.
- **«Ya lo anuncia…»** quiere decir que una página dice que un programa ya lo hace. Que
  no aparezca no quiere decir que no lo haga, sino que no lo sabemos: pregunta.
- **Gasto**: `--max-usd` pone tope a cada pasada. `--searches` es lo caro, porque la
  pasarela cobra cada consulta a Google que hace el modelo (una pregunta amplia costó
  1,24 $). `PROSPECT_READER_MODEL` elige el modelo que lee las ofertas.

### Ofertas de empleo en el panel

*Analizar ofertas* en un nicho hace por su cuenta la parte de las ofertas, para
cualquier nicho, con los topes de gasto en la página. Comparte `pain_runs/` con el
script, así que lo que lee uno el otro no lo vuelve a pagar. Su hoja va a
`prospector/jobs/<nicho>.json` (`jobs.py`). Para cada grupo de tareas de las ofertas:

- **veredicto**: lo hace un agente (una persona revisa), lo prepara un agente (una
  persona decide) o necesita a una persona. Nunca por encima de lo que dijeron quienes
  leyeron las ofertas.
- **dónde**: *entre programas* (el trabajo llega por correo, PDF, WhatsApp, el portal de
  otra empresa…) o *dentro del programa* (los datos ya están en su ERP, donde llegará
  antes su propio asistente de IA).
- **ya lo anuncia…**: solo cuando lo dice una página puesta en «Páginas de los
  programas», comprobado cita a cita.

## Cómo funciona la búsqueda (y por qué es intercambiable)

`web_search` es una **herramienta del servidor de Anthropic**, no algo que sepa hacer el
modelo: solo funciona si tu pasarela llega a Anthropic y permite esa función. Hay dos
opciones, con `SEARCH_BACKEND`:

| `SEARCH_BACKEND` | Qué hace | Cuándo usarla |
|---|---|---|
| `gemini` | Gemini con Google Search, por el punto de acceso compatible con OpenAI. Devuelve las fuentes. | Cuando `web_search` de Anthropic no está disponible (lo normal detrás de una pasarela). |
| `anthropic` | La herramienta `web_search` de Claude. | Con la API de Anthropic directa, o una pasarela que la deje pasar. |

En los dos casos Claude sigue haciendo todo el razonamiento y la puntuación: solo cambia
quién trae los datos.

**Por qué aquí es `gemini`:** esta LiteLLM sirve Claude a través de Vertex AI, donde una
política de la organización de GCP (`constraints/vertexai.allowedPartnerModelFeatures`)
bloquea `web_search` para los modelos *de socios* como los de Anthropic. Gemini es
*propio* de Vertex, así que la política no le afecta y su búsqueda funciona.
`check_setup.py` comprueba cuál tienes.

## Idioma de lo que escribe

Lo que escribe la investigación (notas de descubrimiento, resúmenes y veredictos) y los
correos van en el idioma de **`OUTPUT_LANGUAGE`**, un solo ajuste en
`prospector/config.py` que se puede cambiar en `.env`:

```bash
OUTPUT_LANGUAGE=spanish   # o: english
```

Cámbialo y todo el proceso cambia de idioma. El inglés es el idioma por defecto del
modelo (sin instrucción extra); el español usa un registro de empresa natural y trata
de *usted*. Los nombres de empresa, las direcciones web y otros nombres propios se
dejan tal cual. **Este repositorio viene en `spanish`.** El correo sigue el mismo ajuste,
aunque el selector de idioma de cada correo en el panel manda para ese correo.

Solo afecta a las investigaciones *nuevas*: las empresas ya guardadas mantienen el
idioma en que se escribieron.

## Sin trabajo repetido

**Descubrir** nunca vuelve a investigar una empresa que ya tienes. Antes de gastar,
descarta las candidatas que coinciden con una empresa guardada por **nombre o dominio
web** (sin importar mayúsculas ni la forma de la dirección), y las repetidas dentro de
la misma tanda. Una empresa cuya investigación *falló* sigue disponible, para que un
error pasajero se pueda reintentar.

*Investigar empresas concretas* es la excepción a propósito: nunca filtra, para que
puedas volver a investigar una empresa cuando quieras. Volver a investigar guarda la
ficha anterior y añade la nueva como otra tanda: no se borra nada, así que puedes
compararlas o limpiar la vieja tú.

Por ese filtro, repetir el descubrimiento en el mismo nicho no devolvería nada nuevo.
Por eso descubrir **sigue intentándolo**: vuelve a preguntar al modelo con una lista
creciente de «ya tenemos estas, busca otras» hasta reunir las empresas nuevas que
pediste o agotar de verdad el nicho. Los ajustes (`MAX_DISCOVERY_ATTEMPTS`,
`DISCOVERY_OVERSHOOT`, `MAX_EXCLUDE_HINTS`) están al principio de
`prospector/service.py`.

`scripts/populate.py`, el que corre solo con cron, usa el mismo filtro, así que solo
investiga empresas que no están en la base.

## Ajustar a quién buscas

Edita **`prospector/icp.py`**: ese fichero describe quién eres y cómo es un cliente que
encaja. La calificación lo lee tal cual; cuanto más preciso, mejores puntuaciones. No
hay que cambiar nada más.

## Tests

```bash
pip install -r requirements-dev.txt
pytest
```

Cubren la base de datos, la capa de servicio, la API HTTP, los dolores y las funciones
que leen JSON. Nunca llaman al modelo ni a la red: cada test usa un fichero SQLite
desechable y las llamadas al modelo están simuladas, así que son rápidos y gratis.

## Estructura

El código vive en el paquete `prospector/`; los puntos de entrada, en la raíz.

| Ruta | Qué hace |
|------|----------|
| `prospector/icp.py`     | Tu perfil de cliente ideal: **edítalo para cambiar a quién buscas**. |
| `prospector/config.py`  | Cliente y modelos; cambia entre Anthropic y LiteLLM. |
| `prospector/search.py`  | Búsqueda web con fuentes; intercambiable (Gemini / Anthropic). |
| `prospector/agent.py`   | El núcleo: `discover_candidates()`, `research_company()`, `qualify_company()`, `run_prospect()`. |
| `prospector/pains.py`, `job_ads.py`, `webpages.py` | [Dolores del sector](#dolores-del-sector): ofertas, páginas de programas y la hoja hecha con ellas. |
| `prospector/niches.py`, `jobs.py`, `software.py`, `signals.py`, `phones.py` | Las entidades del panel: cobertura de nichos, ofertas, software, señales de webs y reseñas, teléfonos. |
| `prospector/pain_map.py` | [Dolores](#dolores): los dolores de cada nicho, sus pruebas y lo que contestan en las llamadas. |
| `prospector/calls.py`   | La vista de Llamadas y las guías de cada nicho. |
| `prospector/tasks.py`   | La única investigación en segundo plano que corre el panel a la vez. |
| `prospector/db.py`      | La base SQLite (`prospector.db`): empresas, tandas, dolores y pruebas. |
| `prospector/gmailer.py` | Envío por Gmail y detección de respuestas (archivado). Ver [docs/gmail-setup.md](docs/gmail-setup.md). |
| `prospector/service.py` | Une el agente y la base; lo comparten los scripts y el servidor web. |
| `prospector/server.py`  | El servidor FastAPI y el panel (`prospector/static/index.html`). |
| `run_server.py`         | Arranca el panel. |
| `scripts/check_setup.py`   | Diagnóstico: qué sirve y qué permite tu pasarela. **Ejecútalo primero.** |
| `scripts/niche_pains.py`   | Investiga los dolores de un nicho, sumando a las pasadas anteriores. |
| `scripts/gmail_auth.py`    | Autorización de Gmail, una sola vez. |
| `scripts/import_results.py`| Pasa a la base un `results.json` antiguo. |

## Problemas frecuentes

**La pasarela devuelve 302 «Please authenticate via the warp client».** La pasarela
`aigate.i2cat.net` está detrás de Cloudflare Access: con WARP conectado hace falta
además una sesión de Access vigente. Ejecuta `warp-cli debug access-reauth` e inicia
sesión en la página que se abre. La dirección antigua (`http://192.168.132.144:4000`)
ya no acepta conexiones.

**«Your credit balance is too low»**: la clave funciona, pero la cuenta necesita
créditos. Añádelos en console.anthropic.com → Plans & Billing, o apunta
`ANTHROPIC_BASE_URL` a LiteLLM.

**LiteLLM: «Invalid proxy server token passed»**: estás mandando una clave de
Anthropic. LiteLLM quiere su propia *clave virtual* (en su interfaz, o con
`POST /key/generate`).

**LiteLLM: `NotFoundError` / modelo desconocido**: LiteLLM nombra los modelos según su
configuración, que puede no coincidir con los nombres públicos de Anthropic. Ejecuta
`check_setup.py` para ver cuáles sirve y pon `PROSPECT_MODEL` en `.env`.

**`web_search` rechazada / «Organization Policy constraint ... allowedPartnerModelFeatures»**:
tu organización de GCP bloquea la función para los modelos de Anthropic en Vertex. O un
administrador de GCP permite `publishers/anthropic/models/<modelo>:web_search`, o pones
`SEARCH_BACKEND=gemini` (lo que hace este proyecto por defecto).

**La búsqueda no devuelve fuentes o parece contestar de memoria**: buscar lo decide el
modelo, y puede saltárselo si cree que ya sabe la respuesta. Las instrucciones de
investigación le obligan a buscar. Si `check_setup.py` dice «cited no sources»,
comprueba que tu pasarela deja pasar `web_search_options` a Vertex. Con aigate, las
fuentes llegan en `vertex_ai_grounding_metadata`, y `search.py` ya las lee de ahí.

**La salida estructurada se «ignora en silencio»**: es lo esperado por esta ruta:
LiteLLM/Vertex acepta `output_config.format` y devuelve texto igualmente. `agent.py` lo
detecta con `config.use_native_structured_output()` y pasa a pedir JSON en las
instrucciones, leyéndolo con cuidado. Puedes forzar un modo con
`STRUCTURED_OUTPUT=native|prompted`.

**TLS / `CERTIFICATE_VERIFY_FAILED`**: algunas redes (de empresa o VPN) interceptan el
TLS. `curl` funciona porque confía en los certificados del sistema; Python no, porque
el SDK comprueba contra el paquete de `certifi`. `config.make_client()` ya apunta a los
del sistema, pero si llamas al agente desde un script tuyo:

```bash
export SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt
```

Nunca lo «arregles» desactivando la verificación: así se sigue verificando, solo que
contra los certificados que ya incluyen el de la pasarela.

## Gasto

Investigar y calificar una empresa son unas 2 llamadas a Claude más búsquedas web, y
cada consulta a Google que hace Gemini a través de la pasarela cuesta unos 0,035 $.
Cada investigación del panel tiene su tope de gasto y escribe en su registro lo que ha
gastado. La pasarela devuelve el coste de cada llamada (`x-litellm-response-cost`), y
`pains.CostMeter` lo suma.

## Ideas para ampliar

- **Mandar a un CRM**: escribir las empresas A en una hoja de Google, Airtable o HubSpot.
- **Avisos**: avisar (por correo o Slack) cuando una pasada de `populate.py` encuentre
  una empresa A.
- **Más idiomas**: `OUTPUT_LANGUAGE` conoce inglés y español; solo hay que ampliar el
  mapa de `prospector/config.py`.
