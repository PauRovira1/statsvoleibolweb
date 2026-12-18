/* Lo que comparten /tienda y /tienda/admin: el tema, los pedidos al
 * servidor, el formato de los pesos y los dibujos de las prendas.
 *
 * Los dibujos son la "foto" de cada articulo mientras no haya fotos de
 * verdad: se arman aca con SVG para no depender de archivos de imagen, y se
 * marcan siempre como referenciales.
 */

const $ = s => document.querySelector(s);
const $$ = s => Array.from(document.querySelectorAll(s));

function esc(valor){
  return String(valor == null ? "" : valor)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}

const pesos = n => "$" + Math.round(Number(n) || 0).toLocaleString("es-CL");

const fechaHora = epoca => !epoca ? "" : new Date(epoca * 1000).toLocaleString("es-CL", {
  timeZone: "America/Santiago", day: "2-digit", month: "2-digit", year: "numeric",
  hour: "2-digit", minute: "2-digit", hour12: false,
});

// ----------------------------------------------------------------------
// El tema: la misma cuenta y la misma clave que la pagina de estadisticas,
// asi el que eligio oscuro alla lo ve oscuro aca.
// ----------------------------------------------------------------------
const TEMA = "voley.tema";
const TEMAS = ["auto", "claro", "oscuro"];
const ICONO_TEMA = {auto: "🌗", claro: "☀", oscuro: "☾"};
const prefiereClaro = window.matchMedia("(prefers-color-scheme: light)");
let tema = "auto";
try{ tema = localStorage.getItem(TEMA) || "auto"; }catch(_){}
if(!TEMAS.includes(tema)) tema = "auto";

function aplicarTema(){
  document.documentElement.dataset.tema =
    tema !== "auto" ? tema : (prefiereClaro.matches ? "claro" : "oscuro");
  const boton = $("#btnTema");
  if(boton){
    boton.textContent = ICONO_TEMA[tema];
    boton.title = {auto: "Tema: el del navegador", claro: "Tema: claro", oscuro: "Tema: oscuro"}[tema];
  }
}
prefiereClaro.addEventListener("change", () => { if(tema === "auto") aplicarTema(); });
$("#btnTema").addEventListener("click", () => {
  tema = TEMAS[(TEMAS.indexOf(tema) + 1) % TEMAS.length];
  try{ localStorage.setItem(TEMA, tema); }catch(_){}
  aplicarTema();
});
aplicarTema();

// ----------------------------------------------------------------------
// Pedidos al servidor
// ----------------------------------------------------------------------
// Comprimido como en la pagina de estadisticas: el WAF de CloudFront corta
// cuerpos de mas de 8 KB y sus reglas a veces confunden un texto con un
// ataque. Comprimido es chico y opaco; el servidor acepta las dos formas.
async function empaquetar(datos){
  const texto = JSON.stringify(datos);
  if(typeof CompressionStream === "undefined") return texto;
  try{
    const flujo = new Blob([texto]).stream().pipeThrough(new CompressionStream("gzip"));
    const bytes = new Uint8Array(await new Response(flujo).arrayBuffer());
    let binario = "";
    for(let i = 0; i < bytes.length; i += 0x8000)
      binario += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
    return JSON.stringify({z: btoa(binario)});
  }catch(_){
    return texto;
  }
}

async function pedirApi(ruta, {datos, cabeceras} = {}){
  const opciones = {method: datos ? "POST" : "GET", headers: {...(cabeceras || {})}};
  if(datos){
    opciones.headers["Content-Type"] = "application/json";
    opciones.body = await empaquetar(datos);
  }
  let r;
  try{
    r = await fetch(ruta, opciones);
  }catch(_){
    return {ok: false, mensaje: "Sin conexión con el servidor. Revisa tu internet e intenta de nuevo."};
  }
  try{
    const respuesta = await r.json();
    respuesta._estado = r.status;
    return respuesta;
  }catch(_){
    return {ok: false, _estado: r.status, mensaje: r.status === 403
      ? "El servidor rechazó el envío (403). Intenta de nuevo y, si se repite, avisa al club."
      : `El servidor contestó algo inesperado (${r.status}). Intenta de nuevo.`};
  }
}

// ----------------------------------------------------------------------
// Las prendas, dibujadas. Colores de muestra: verde, blanco, rojo y negro.
// ----------------------------------------------------------------------
const COLORES = {
  local:    {cuerpo: "#0f7a3d", detalle: "#ffffff", texto: "#ffffff"},
  visita:   {cuerpo: "#f4f5f7", detalle: "#c8102e", texto: "#c8102e"},
  entreno:  {cuerpo: "#20252d", detalle: "#c8102e", texto: "#ffffff"},
  inferior: {cuerpo: "#15181d", detalle: "#0f7a3d"},
};

const FORMA_POLERA = {
  corta: "M42 12 L26 17 L6 33 L17 51 L30 45 L30 110 L90 110 L90 45 L103 51 L114 33 L94 17 L78 12 C73 22 47 22 42 12 Z",
  sin:   "M42 12 L33 14 C33 33 31 42 26 48 L26 110 L94 110 L94 48 C89 42 87 33 87 14 L78 12 C73 27 47 27 42 12 Z",
};

function polera({colores = COLORES.local, manga = "corta", numero = "", nombre = "", espalda = false} = {}){
  const {cuerpo, detalle, texto} = colores;
  const cuello = manga === "sin" ? "M42 12 C47 27 73 27 78 12" : "M42 12 C47 22 73 22 78 12";
  const puños = manga === "corta"
    ? `<path d="M8 36 L18 52" stroke="${detalle}" stroke-width="3"/><path d="M112 36 L102 52" stroke="${detalle}" stroke-width="3"/>`
    : "";
  const costados = `<path d="M${manga === "sin" ? 27 : 31} 60 V108" stroke="${detalle}" stroke-width="2.5" opacity=".9"/>
                    <path d="M${manga === "sin" ? 93 : 89} 60 V108" stroke="${detalle}" stroke-width="2.5" opacity=".9"/>`;
  let marcas;
  if(espalda){
    const largo = String(nombre || "").length;
    const tamano = largo > 10 ? 7 : largo > 7 ? 8.5 : 10;
    marcas = `<text x="60" y="44" text-anchor="middle" font-size="${tamano}" font-weight="700"
                fill="${texto}" font-family="system-ui,sans-serif" letter-spacing=".5">${esc(nombre)}</text>
              <text x="60" y="92" text-anchor="middle" font-size="40" font-weight="800"
                fill="${texto}" font-family="system-ui,sans-serif">${esc(numero)}</text>`;
  }else{
    marcas = `<circle cx="47" cy="40" r="5" fill="${detalle}"/>
              <text x="60" y="88" text-anchor="middle" font-size="30" font-weight="800"
                fill="${texto}" font-family="system-ui,sans-serif">${esc(numero)}</text>`;
  }
  return `<svg viewBox="0 0 120 120" class="prenda" aria-hidden="true">
    <path d="${FORMA_POLERA[manga]}" fill="${cuerpo}" stroke="#0006" stroke-width="1.2" stroke-linejoin="round"/>
    <path d="${cuello}" fill="none" stroke="${detalle}" stroke-width="3"/>
    ${puños}${costados}${marcas}
  </svg>`;
}

function inferior(tipo = "Short"){
  const {cuerpo, detalle} = COLORES.inferior;
  const forma = tipo === "Calza"
    ? "M36 18 L84 18 L88 92 L66 95 L60 48 L54 95 L32 92 Z"
    : "M28 26 L92 26 L99 90 L66 96 L60 60 L54 96 L21 90 Z";
  const cintura = tipo === "Calza" ? [36, 18, 48] : [28, 26, 64];
  return `<svg viewBox="0 0 120 120" class="prenda" aria-hidden="true">
    <path d="${forma}" fill="${cuerpo}" stroke="#0006" stroke-width="1.2" stroke-linejoin="round"/>
    <rect x="${cintura[0]}" y="${cintura[1]}" width="${cintura[2]}" height="7" fill="${detalle}"/>
    <path d="M${tipo === "Calza" ? 34 : 25} ${tipo === "Calza" ? 40 : 45} L${tipo === "Calza" ? 33 : 23} 88"
          stroke="${detalle}" stroke-width="2.5"/>
    <path d="M${tipo === "Calza" ? 86 : 95} ${tipo === "Calza" ? 40 : 45} L${tipo === "Calza" ? 87 : 97} 88"
          stroke="${detalle}" stroke-width="2.5"/>
  </svg>`;
}

// La "foto" de un articulo: sus prendas una al lado de la otra, un poco
// encimadas. inferiorTipo es "Short", "Calza" o "" (todavia no se eligio la
// categoria: se dibuja el short).
function miniatura(producto, {inferiorTipo = "", entreno = ""} = {}){
  const piezas = [];
  const c = producto.contenido;
  if(c.juego >= 1) piezas.push(polera({colores: COLORES.local, numero: "7"}));
  if(c.juego >= 2) piezas.push(polera({colores: COLORES.visita, numero: "7"}));
  if(c.entreno){
    const manga = (producto.entreno_fijo || entreno) === "sin" ? "sin" : "corta";
    piezas.push(polera({colores: COLORES.entreno, manga, numero: "7"}));
  }
  if(c.inferior) piezas.push(inferior(inferiorTipo || "Short"));

  const ancho = 240, lado = 112;
  const paso = piezas.length > 1 ? Math.min(92, (ancho - lado) / (piezas.length - 1)) : 0;
  const inicio = (ancho - (lado + paso * (piezas.length - 1))) / 2;
  const capas = piezas.map((svg, i) =>
    svg.replace('<svg viewBox="0 0 120 120"',
                `<svg x="${inicio + paso * i}" y="12" width="${lado}" height="${lado}" viewBox="0 0 120 120"`));
  return `<svg viewBox="0 0 ${ancho} 136" class="miniatura" role="img"
               aria-label="Dibujo referencial de ${esc(producto.nombre)}">${capas.join("")}</svg>`;
}

// La guia de tallas: una polera y un short con las medidas marcadas, y la
// tabla de cada uno. Las medidas son las del catalogo (tentativas).
function guiaDeTallas(guia){
  const flecha = (x1, y1, x2, y2, letra, lx, ly) => `
    <line x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}" stroke="var(--acento)" stroke-width="2"
          marker-start="url(#punta)" marker-end="url(#punta)"/>
    <text x="${lx}" y="${ly}" font-size="9.5" font-weight="700" fill="var(--acento)"
          font-family="system-ui,sans-serif">${letra}</text>`;
  const dibujo = `<svg viewBox="0 0 260 130" class="dibujoGuia" role="img"
        aria-label="Dónde se mide el ancho (A) y el largo (B) de la polera, y la cintura y el largo del short">
      <defs><marker id="punta" viewBox="0 0 10 10" refX="5" refY="5" markerWidth="5" markerHeight="5"
        orient="auto-start-reverse"><path d="M0 0 L10 5 L0 10 Z" fill="var(--acento)"/></marker></defs>
      <svg x="0" y="5" width="120" height="120" viewBox="0 0 120 120">${polera({colores: COLORES.visita}).replace(/<\/?svg[^>]*>/g, "")}
        ${flecha(32, 58, 88, 58, "A", 56, 53)}${flecha(102, 14, 102, 108, "B", 106, 64)}</svg>
      <svg x="135" y="5" width="120" height="120" viewBox="0 0 120 120">${inferior("Short").replace(/<\/?svg[^>]*>/g, "")}
        ${flecha(28, 16, 92, 16, "Cintura", 40, 11)}${flecha(108, 28, 108, 94, "Largo", 82, 110)}</svg>
    </svg>`;
  const tabla = (titulo, datos) => `
    <div class="tablaGuia"><h4>${esc(titulo)}</h4><table>
      <thead><tr><th>Talla</th>${datos.columnas.map(c => `<th class="num">${esc(c)}</th>`).join("")}</tr></thead>
      <tbody>${Object.entries(datos.filas).map(([talla, medidas]) =>
        `<tr><td><strong>${esc(talla)}</strong></td>${medidas.map(m => `<td class="num">${m} cm</td>`).join("")}</tr>`).join("")}
      </tbody></table></div>`;
  return `${dibujo}
    <div class="tablasGuia">${tabla("Poleras (juego y entrenamiento)", guia.poleras)}
      ${tabla("Short", guia.short)}${tabla("Calza", guia.calza)}</div>
    <p class="nota">Medidas tentativas, tomadas con la prenda estirada sobre una mesa. El ancho (A) va
      de axila a axila; el largo (B), del hombro al borde de abajo. La cintura se mide sin estirar.</p>`;
}
