/* El admin de la tienda (/tienda/admin).
 *
 * Lo que se hace aca: abrir cada pedido, mirar el comprobante, escribir el
 * monto que dice, y marcarlo. "Correcto" solo se puede tocar si el monto es
 * EXACTAMENTE el total del pedido; eso es lo que manda el pedido a la hoja
 * del proveedor. Si no coincide, queda como "Monto no coincide" con lo que
 * se pago anotado, para avisarle a la familia.
 *
 * El token de la contraseña vive en sessionStorage: se olvida al cerrar la
 * pestaña, que en un computador compartido del club es lo que corresponde.
 */

const TOKEN = "voley.tienda.token";
let token = "";
try{ token = sessionStorage.getItem(TOKEN) || ""; }catch(_){}

let pedidos = [];
let ESTADOS = {};
let filtroEstado = "todos";
let abierto = null;

const IMAGENES = /\.(jpe?g|png|webp)$/i;

function cabeceras(){ return token ? {"X-Clave-Tienda": token} : {}; }

function aviso(caja, texto, ok){
  caja.hidden = !texto;
  caja.textContent = texto || "";
  caja.className = "mensaje" + (texto ? (ok ? " ok" : " error") : "");
}
const mensaje = (texto, ok) => aviso($("#mensaje"), texto, ok);

async function api(ruta, datos){
  const r = await pedirApi(ruta, {datos, cabeceras: cabeceras()});
  if(r._estado === 401 || r.clave) bloquear("La sesión venció. Escribe la contraseña de nuevo.");
  return r;
}

// ----------------------------------------------------------------------
// La contraseña
// ----------------------------------------------------------------------
function bloquear(texto){
  token = "";
  try{ sessionStorage.removeItem(TOKEN); }catch(_){}
  $("#panel").hidden = true;
  $("#candadoTienda").hidden = false;
  aviso($("#avisoClave"), texto || "", false);
  $("#claveTienda").focus();
}

$("#formClave").addEventListener("submit", async ev => {
  ev.preventDefault();
  const clave = $("#claveTienda").value;
  if(!clave) return aviso($("#avisoClave"), "Escribe la contraseña.", false);
  aviso($("#avisoClave"), "Comprobando…", true);
  const r = await pedirApi("/api/tienda/clave", {datos: {clave}});
  $("#claveTienda").value = "";
  if(!r.ok || !r.token) return aviso($("#avisoClave"), r.mensaje || "Contraseña incorrecta.", false);
  token = r.token;
  try{ sessionStorage.setItem(TOKEN, token); }catch(_){}
  aviso($("#avisoClave"), "", true);
  entrar();
});

$("#btnSalir").addEventListener("click", () => bloquear(""));

async function entrar(){
  $("#candadoTienda").hidden = true;
  $("#panel").hidden = false;
  await cargar();
}

// ----------------------------------------------------------------------
// La lista
// ----------------------------------------------------------------------
async function cargar(){
  $("#btnActualizar").disabled = true;
  const r = await api("/api/tienda/pedidos");
  $("#btnActualizar").disabled = false;
  if(!r.ok){
    if(!r.clave) mensaje(r.mensaje || "No se pudieron leer los pedidos.", false);
    return;
  }
  pedidos = r.pedidos;
  ESTADOS = r.estados;
  const categorias = [...new Set(pedidos.map(p => `${p.jugador.categoria} ${p.jugador.rama}`))].sort();
  const elegida = $("#filtroCategoria").value;
  $("#filtroCategoria").innerHTML = `<option value="">Todas las categorías</option>` +
    categorias.map(c => `<option${c === elegida ? " selected" : ""}>${esc(c)}</option>`).join("");
  $("#pie").textContent = `${pedidos.length} pedidos en total · guardados en ${
    r.almacen === "s3" ? "S3" : "el disco de esta PC"}. Los enlaces a los comprobantes vencen en 15 minutos: si uno no abre, toca Actualizar.`;
  pintar();
}
$("#btnActualizar").addEventListener("click", () => { mensaje(""); cargar(); });

const pagados = p => ["verificado", "entregado"].includes(p.estado);

function pintarIndicadores(){
  const contar = estado => pedidos.filter(p => p.estado === estado);
  const suma = (lista, campo) => lista.reduce((s, p) => s + (p[campo] || 0), 0);
  const tarjetas = [
    ["pendiente", "Por revisar", contar("pendiente").length, pesos(suma(contar("pendiente"), "total")) + " por confirmar"],
    ["diferencia", "Monto no coincide", contar("diferencia").length, "hay que contactarlos"],
    ["verificado", "Pago correcto", pedidos.filter(pagados).length,
     `${contar("entregado").length} ya entregados`],
    ["", "Recaudado", pesos(suma(pedidos.filter(pagados), "monto_pagado")), "solo pagos correctos"],
  ];
  $("#indicadores").innerHTML = tarjetas.map(([clase, titulo, valor, base]) => `
    <div class="indicador ${clase}"><div class="valor">${esc(valor)}</div>
      <div class="titulo">${esc(titulo)}</div><div class="base">${esc(base)}</div></div>`).join("");
}

function pintarChips(){
  const opciones = [["todos", "Todos", pedidos.length],
    ...Object.entries(ESTADOS).map(([e, nombre]) => [e, nombre, pedidos.filter(p => p.estado === e).length])];
  $("#chips").innerHTML = opciones.map(([e, nombre, n]) =>
    `<button type="button" role="tab" data-estado="${e}" class="${e === filtroEstado ? "activa" : ""}"
             aria-selected="${e === filtroEstado}">${esc(nombre)}<span class="n">${n}</span></button>`).join("");
}

$("#chips").addEventListener("click", ev => {
  const boton = ev.target.closest("[data-estado]");
  if(!boton) return;
  filtroEstado = boton.dataset.estado;
  pintar();
});
$("#busca").addEventListener("input", () => pintarLista());
$("#filtroCategoria").addEventListener("change", () => pintarLista());

function visibles(){
  const texto = $("#busca").value.trim().toLocaleLowerCase("es-CL");
  const categoria = $("#filtroCategoria").value;
  return pedidos.filter(p => {
    if(filtroEstado !== "todos" && p.estado !== filtroEstado) return false;
    if(categoria && `${p.jugador.categoria} ${p.jugador.rama}` !== categoria) return false;
    if(!texto) return true;
    const apoderado = p.contacto.apoderado || {};
    return [p.codigo, p.jugador.nombre, p.jugador.nombre_polera, String(p.jugador.numero),
            p.contacto.correo, p.contacto.telefono, apoderado.nombre, apoderado.telefono]
      .some(v => String(v || "").toLocaleLowerCase("es-CL").includes(texto));
  });
}

function pintar(){
  pintarIndicadores();
  pintarChips();
  pintarLista();
}

function pintarLista(){
  const lista = visibles();
  $("#lista").innerHTML = lista.length
    ? lista.map(fila).join("")
    : `<p class="nota" style="padding:14px;margin:0">${pedidos.length
        ? "No hay pedidos con ese filtro." : "Todavía no llega ningún pedido."}</p>`;
}

function fila(p){
  const esEste = abierto === p.id;
  const marcas = [];
  if(p.numero_repetido && p.numero_repetido.length)
    marcas.push(`<span class="marcaRepetido" title="Mismo número y categoría que ${esc(p.numero_repetido.join(", "))}">⚠ N° repetido</span>`);
  if(!p.pago.comprobante) marcas.push(`<span title="Sin comprobante adjunto">sin comprobante</span>`);
  return `<button type="button" class="filaPedido${esEste ? " abierto" : ""}" data-id="${esc(p.id)}" aria-expanded="${esEste}">
      <span class="codigo">${esc(p.codigo)}<span class="cuando">${esc(fechaHora(p.creado))}</span></span>
      <span class="quien"><strong>${esc(p.jugador.nombre)}</strong>
        <small>${esc(p.jugador.categoria)} ${esc(p.jugador.rama)} · N° ${esc(p.jugador.numero)} ·
          ${esc(p.jugador.nombre_polera)}${marcas.length ? `<span class="marcas">${marcas.join("")}</span>` : ""}</small></span>
      <span class="monto">${pesos(p.total)}</span>
      <span class="estado ${esc(p.estado)}">${esc(ESTADOS[p.estado] || p.estado)}</span>
    </button>${esEste ? detalle(p) : ""}`;
}

$("#lista").addEventListener("click", ev => {
  const filaHtml = ev.target.closest(".filaPedido");
  if(filaHtml){
    abierto = abierto === filaHtml.dataset.id ? null : filaHtml.dataset.id;
    pintarLista();
    if(abierto){
      const abiertoHtml = $(`.filaPedido[data-id="${abierto}"]`);
      if(abiertoHtml) abiertoHtml.scrollIntoView({block: "nearest", behavior: "smooth"});
    }
    return;
  }
  const accion = ev.target.closest("[data-accion]");
  if(accion) actuar(accion.dataset.accion, accion.closest(".detallePedido"));
});

// ----------------------------------------------------------------------
// Un pedido abierto
// ----------------------------------------------------------------------
const soloDigitos = texto => String(texto || "").replace(/\D/g, "");

function detalle(p){
  const c = p.contacto, apoderado = c.apoderado;
  const telefono = numero => {
    const digitos = soloDigitos(numero);
    return `<a href="tel:${esc(digitos)}">${esc(numero)}</a> ·
            <a href="https://wa.me/${esc(digitos)}" target="_blank" rel="noopener">WhatsApp</a>`;
  };
  const items = p.items.map(i => `<tr><td>${esc(i.nombre)}<br><small class="nota">${esc(
      i.descripcion.replace(/^\d+ x [^(]+\(?/, "").replace(/\)$/, ""))}</small></td>
      <td class="num">${i.cantidad}</td><td class="num">${pesos(i.subtotal)}</td></tr>`).join("");
  const comprobante = !p.pago.comprobante
    ? `<div class="sinFoto">${p.pago.medio === "link"
        ? "Pagó con el link de pago: revisa el pago en el panel del servicio."
        : "Este pedido no trae comprobante."}</div>`
    : IMAGENES.test(p.pago.comprobante)
      ? `<a href="${esc(p.comprobante_url)}" target="_blank" rel="noopener" title="Abrir en grande">
           <img src="${esc(p.comprobante_url)}" alt="Comprobante del pedido ${esc(p.codigo)}"></a>`
      : `<div class="sinFoto"><a class="enlace" href="${esc(p.comprobante_url)}" target="_blank"
           rel="noopener">Abrir el comprobante (${esc(p.pago.comprobante.split(".").pop().toUpperCase())}) ↗</a></div>`;
  const historial = (p.historial || []).slice().reverse().map(h =>
    `<li>${esc(fechaHora(h.cuando))} · ${esc(ESTADOS[h.estado] || h.estado)}${
      h.monto != null && h.quien === "admin" ? ` · ${pesos(h.monto)}` : ""}${
      h.nota ? ` · “${esc(h.nota)}”` : ""}</li>`).join("");
  const montoInicial = p.monto_pagado != null ? p.monto_pagado.toLocaleString("es-CL") : "";

  return `<div class="detallePedido" data-id="${esc(p.id)}">
    <div>
      <h3>Artículos</h3>
      <div class="tabla"><table>
        <thead><tr><th>Artículo</th><th class="num">Cant.</th><th class="num">Subtotal</th></tr></thead>
        <tbody>${items}<tr class="sumaTotal"><td colspan="2">Total</td><td class="num">${pesos(p.total)}</td></tr></tbody>
      </table></div>
      <h3 style="margin-top:14px">Jugador y contacto</h3>
      <dl class="datosPedido">
        <dt>Jugador(a)</dt><dd>${esc(p.jugador.nombre)}</dd>
        <dt>Categoría</dt><dd>${esc(p.jugador.categoria)} ${esc(p.jugador.rama)}</dd>
        <dt>Polera</dt><dd>N° ${esc(p.jugador.numero)} · ${esc(p.jugador.nombre_polera)}${
          p.numero_repetido && p.numero_repetido.length
            ? ` <span class="marcaRepetido">⚠ también pedido en ${esc(p.numero_repetido.join(", "))}</span>` : ""}</dd>
        <dt>Correo</dt><dd><a href="mailto:${esc(c.correo)}?subject=${encodeURIComponent("Pedido " + p.codigo)}">${esc(c.correo)}</a></dd>
        <dt>Teléfono</dt><dd>${telefono(c.telefono)}</dd>
        ${apoderado ? `<dt>Apoderado(a)</dt><dd>${esc(apoderado.nombre)} · ${telefono(apoderado.telefono)}</dd>` : ""}
        <dt>Pago</dt><dd>${p.pago.medio === "link" ? "Link de pago" : "Transferencia"}</dd>
      </dl>
      <h3>Historial</h3>
      <ul class="historial">${historial}</ul>
    </div>
    <div>
      <h3>Comprobante</h3>
      <div class="comprobante">${comprobante}</div>
      <div class="verificacion">
        <div>Total del pedido: <strong>${pesos(p.total)}</strong></div>
        <label class="nota" for="monto-${esc(p.id)}">Monto que dice el comprobante</label>
        <div class="filaMonto">
          <input id="monto-${esc(p.id)}" data-monto inputmode="numeric" autocomplete="off"
                 placeholder="Ej: ${pesos(p.total).replace("$", "")}" value="${esc(montoInicial)}">
          <button type="button" data-accion="igualar" title="Escribir el total del pedido">= total</button>
        </div>
        <div class="comparacion" data-comparacion></div>
        <label class="nota" for="nota-${esc(p.id)}">Nota interna (opcional)</label>
        <textarea id="nota-${esc(p.id)}" data-nota placeholder="Ej: transfirió desde la cuenta de la mamá">${esc(p.nota || "")}</textarea>
        <div class="acciones">
          <button type="button" class="primario" data-accion="verificado">✓ Correcto</button>
          <button type="button" data-accion="diferencia">Monto no coincide</button>
          ${pagados(p) && p.estado !== "entregado" ? `<button type="button" data-accion="entregado">Marcar entregado</button>` : ""}
          ${p.estado !== "pendiente" ? `<button type="button" class="tenue" data-accion="pendiente">Volver a revisar</button>` : ""}
          ${p.estado !== "rechazado" ? `<button type="button" class="peligro" data-accion="rechazado">Rechazar</button>` : ""}
        </div>
        <div class="mensaje" data-aviso hidden></div>
      </div>
    </div>
  </div>`;
}

// Lo que dice el monto escrito comparado con el total, mientras se escribe
function compararMonto(detalleHtml){
  const p = pedidos.find(x => x.id === detalleHtml.dataset.id);
  const escrito = soloDigitos(detalleHtml.querySelector("[data-monto]").value);
  const caja = detalleHtml.querySelector("[data-comparacion]");
  const correcto = detalleHtml.querySelector("[data-accion=verificado]");
  const diferencia = detalleHtml.querySelector("[data-accion=diferencia]");
  if(!escrito){
    caja.className = "comparacion";
    caja.textContent = "Escribe el monto del comprobante para compararlo.";
    correcto.disabled = true;
    diferencia.disabled = true;
    return;
  }
  const monto = Number(escrito), resta = monto - p.total;
  caja.className = "comparacion " + (resta === 0 ? "ok" : "mal");
  caja.textContent = resta === 0 ? "✓ Coincide con el total del pedido"
                   : resta < 0 ? `Falta ${pesos(-resta)} (pagó ${pesos(monto)})`
                   : `Sobra ${pesos(resta)} (pagó ${pesos(monto)})`;
  correcto.disabled = resta !== 0;
  diferencia.disabled = resta === 0;
}

// una foto que el navegador no logra mostrar (un HEIC con nombre .jpg, un
// archivo danado o un enlace vencido) deja al menos el enlace para abrirla
$("#lista").addEventListener("error", ev => {
  if(!ev.target.matches(".comprobante img")) return;
  const enlace = ev.target.closest("a");
  enlace.closest(".comprobante").innerHTML = `<div class="sinFoto">No se pudo mostrar la foto.
    <a class="enlace" href="${esc(enlace.href)}" target="_blank" rel="noopener">Abrir el comprobante ↗</a>
    <br><small>Si no abre, toca Actualizar.</small></div>`;
}, true);

$("#lista").addEventListener("input", ev => {
  if(ev.target.matches("[data-monto]")) compararMonto(ev.target.closest(".detallePedido"));
});

// cada vez que se pinta la lista, el detalle abierto arranca comparado
new MutationObserver(() => {
  const abiertoHtml = $(".detallePedido");
  if(abiertoHtml && !abiertoHtml.dataset.listo){
    abiertoHtml.dataset.listo = "1";
    compararMonto(abiertoHtml);
  }
}).observe($("#lista"), {childList: true});

const CONFIRMAR = {
  rechazado: "¿Rechazar este pedido? Sale de la hoja del proveedor y no cuenta para los números.",
  pendiente: "¿Devolver el pedido a «Por revisar»?",
};

async function actuar(accion, detalleHtml){
  const p = pedidos.find(x => x.id === detalleHtml.dataset.id);
  const campoMonto = detalleHtml.querySelector("[data-monto]");
  if(accion === "igualar"){
    campoMonto.value = p.total.toLocaleString("es-CL");
    compararMonto(detalleHtml);
    return;
  }
  if(CONFIRMAR[accion] && !confirm(CONFIRMAR[accion])) return;
  const cajaAviso = detalleHtml.querySelector("[data-aviso]");
  const botones = detalleHtml.querySelectorAll(".acciones button");
  botones.forEach(b => { b.disabled = true; });
  const r = await api("/api/tienda/estado", {
    id: p.id, estado: accion,
    monto_pagado: soloDigitos(campoMonto.value),
    nota: detalleHtml.querySelector("[data-nota]").value,
  });
  if(!r.ok){
    botones.forEach(b => { b.disabled = false; });
    compararMonto(detalleHtml);
    if(!r.clave) aviso(cajaAviso, r.mensaje || "No se pudo guardar.", false);
    return;
  }
  // el pedido vuelve del servidor tal cual quedo; el aviso de numero
  // repetido no viene en esta respuesta, asi que se conserva el que habia
  Object.assign(p, r.pedido, {numero_repetido: p.numero_repetido});
  mensaje(r.mensaje, true);
  pintar();
}

// ----------------------------------------------------------------------
// El Excel
// ----------------------------------------------------------------------
async function descargar(soloProveedor){
  mensaje("Armando el Excel…", true);
  let r;
  try{
    r = await fetch("/api/tienda/excel" + (soloProveedor ? "?solo=proveedor" : ""), {headers: cabeceras()});
  }catch(_){
    return mensaje("Sin conexión con el servidor.", false);
  }
  if(r.status === 401) return bloquear("La sesión venció. Escribe la contraseña de nuevo.");
  if((r.headers.get("Content-Type") || "").includes("json")){
    const j = await r.json();
    return mensaje(j.mensaje || "No se pudo armar el Excel.", false);
  }
  const blob = await r.blob();
  const disposicion = r.headers.get("Content-Disposition") || "";
  const nombre = decodeURIComponent((disposicion.match(/filename\*=UTF-8''([^;]+)/) || [])[1] || "Pedidos_tienda.xlsx");
  const enlace = document.createElement("a");
  enlace.href = URL.createObjectURL(blob);
  enlace.download = nombre;
  document.body.appendChild(enlace);
  enlace.click();
  enlace.remove();
  setTimeout(() => URL.revokeObjectURL(enlace.href), 10000);
  mensaje(`Listo: ${nombre}`, true);
}
$("#btnExcel").addEventListener("click", () => descargar(false));
$("#btnExcelProveedor").addEventListener("click", () => descargar(true));

// ----------------------------------------------------------------------
(async () => {
  if(token){
    const r = await pedirApi("/api/tienda/sesion", {cabeceras: cabeceras()});
    if(r.ok && r.autorizado) return entrar();
  }
  bloquear("");
})();
