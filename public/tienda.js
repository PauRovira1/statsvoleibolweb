/* La pagina publica de la tienda (/tienda).
 *
 * Todo lo que vale lo decide el servidor: el catalogo y los precios bajan de
 * /api/tienda/catalogo y el total se vuelve a calcular alla al recibir el
 * pedido. Aca se arma el formulario, el carrito y la subida del comprobante.
 *
 * Lo escrito se guarda en el navegador mientras se completa (localStorage),
 * asi que recargar la pagina o cerrar el celular no pierde el pedido. La
 * foto del comprobante no se guarda: se vuelve a elegir.
 */

let CATALOGO = null;
let carrito = [];         // [{producto, cantidad, talla, talla_inferior, entreno}]
let comprobante = null;   // {blob, tipo, nombre, clave}  clave: ya subido
const BORRADOR = "voley.tienda.borrador";

const productoPorId = id => CATALOGO.productos.find(p => p.id === id);
const rama = () => ($("#categoria").value.split("|")[0] || "");
const categoria = () => ($("#categoria").value.split("|")[1] || "");
const tipoInferior = () => CATALOGO.inferior_por_rama[rama()] || "";
const medio = () => (document.querySelector("input[name=medio]:checked") || {}).value || "transferencia";
const esMenorPorCategoria = () => categoria().startsWith("Sub-");

// "2 poleras de juego + short/calza" pasa a decir calza o short en cuanto se
// sabe la categoria
function nombreProducto(p){
  const tipo = tipoInferior();
  if(!tipo || !p.contenido.inferior) return p.nombre;
  if(Object.keys(p.contenido).length === 1) return tipo;
  return p.nombre.replace("short/calza", tipo.toLowerCase());
}

const cantidadPrendas = p => (p.contenido.juego || 0) + (p.contenido.entreno || 0);

// ======================================================================
// Armar la pagina
// ======================================================================
async function iniciar(){
  const r = await pedirApi("/api/tienda/catalogo");
  if(!r.ok){
    $("#cargando").textContent = r.mensaje || "No se pudo cargar la tienda. Recarga la página.";
    return;
  }
  CATALOGO = r;
  $("#cargando").hidden = true;
  $("#avisoEjemplo").hidden = !r.datos_de_ejemplo;
  if(!r.recibe_pedidos){
    $("#avisoCerrada").hidden = false;
    $("#avisoCerrada").textContent =
      "Por ahora la tienda no puede recibir pedidos. Vuelve a intentarlo más tarde.";
  }

  const grupos = Object.entries(r.categorias).map(([nombreRama, lista]) =>
    `<optgroup label="${esc(nombreRama)}">${lista.map(c =>
      `<option value="${esc(nombreRama + "|" + c)}">${esc(c)} · ${esc(nombreRama)}</option>`).join("")}</optgroup>`);
  $("#categoria").insertAdjacentHTML("beforeend", grupos.join(""));
  $("#nombrePolera").maxLength = r.largo_nombre;
  $("#guiaTallas").innerHTML = guiaDeTallas(r.guia_tallas);
  pintarCatalogo();
  pintarBanco();

  if(r.link_pago){
    $("#botonLink").href = r.link_pago;
  }else{
    const radio = document.querySelector("input[name=medio][value=link]");
    radio.disabled = true;
    $("#medioLink").classList.add("apagado");
    $("#textoLink").textContent = "Próximamente";
  }

  restaurarBorrador();
  $("#formulario").hidden = false;
  alCambiarCategoria();
  pintarPrevia();
  pintarMedio();
  pintarCarrito();
}

function pintarBanco(){
  const t = CATALOGO.transferencia;
  const filas = [["Titular", t.titular], ["RUT", t.rut], ["Banco", t.banco],
                 ["Tipo de cuenta", t.tipo], ["N° de cuenta", t.numero], ["Correo", t.correo]];
  $("#datosBanco").innerHTML = filas.map(([que, valor]) => `
    <div><dt>${esc(que)}</dt><dd><span>${esc(valor)}</span>
      <button type="button" class="copiar" data-copiar="${esc(valor)}" aria-label="Copiar ${esc(que)}">Copiar</button></dd></div>`
  ).join("");
}

$("#datosBanco").addEventListener("click", async ev => {
  const boton = ev.target.closest("[data-copiar]");
  if(!boton) return;
  try{
    await navigator.clipboard.writeText(boton.dataset.copiar);
    boton.textContent = "Copiado ✓";
  }catch(_){
    boton.textContent = "No se pudo";
  }
  setTimeout(() => { boton.textContent = "Copiar"; }, 1500);
});

// ----------------------------------------------------------------------
// El catalogo
// ----------------------------------------------------------------------
function opcionesTalla(){
  return `<option value="">Elegir</option>` +
         CATALOGO.tallas.map(t => `<option value="${t}">${t}</option>`).join("");
}

function tarjeta(p){
  const c = p.contenido;
  const opciones = [];
  const poleras = cantidadPrendas(p);
  if(poleras)
    opciones.push(`<label>Talla ${poleras > 1 ? "poleras" : "polera"}
      <select data-campo="talla">${opcionesTalla()}</select></label>`);
  if(c.entreno && !p.entreno_fijo)
    opciones.push(`<label>Entrenamiento
      <select data-campo="entreno"><option value="">Elegir</option>
        ${Object.entries(CATALOGO.entreno).map(([v, t]) => `<option value="${v}">${esc(t[0].toUpperCase() + t.slice(1))}</option>`).join("")}
      </select></label>`);
  if(c.inferior)
    opciones.push(`<label><span data-nombre-inferior>Talla short/calza</span>
      <select data-campo="talla_inferior">${opcionesTalla()}</select></label>`);
  opciones.push(`<label>Cantidad
    <span class="cantidad">
      <button type="button" data-paso="-1" aria-label="Uno menos">−</button>
      <input data-campo="cantidad" type="number" inputmode="numeric" min="1"
             max="${CATALOGO.maximo_cantidad}" value="1" aria-label="Cantidad">
      <button type="button" data-paso="1" aria-label="Uno más">+</button>
    </span></label>`);

  return `<article class="producto${p.destacado ? " destacado" : ""}" data-id="${esc(p.id)}">
    <div class="foto"><div data-miniatura>${miniatura(p)}</div>
      <span class="etiquetaFoto">Imagen referencial</span></div>
    <div class="info">
      <h3 data-nombre>${esc(nombreProducto(p))}</h3>
      <p class="detalle">${esc(p.detalle)}</p>
      <p class="precio">${pesos(p.precio)}</p>
      <div class="opciones">${opciones.join("")}</div>
      <button type="button" class="agregar">Agregar al pedido</button>
      <p class="avisoTarjeta" role="status"></p>
    </div>
  </article>`;
}

function pintarCatalogo(){
  $("#catalogo").innerHTML = CATALOGO.productos.map(tarjeta).join("");
}

// lo que cambia en las tarjetas cuando se elige la categoria: el nombre
// (short o calza) y el dibujo
function refrescarTarjetas(){
  const tipo = tipoInferior();
  $$(".producto").forEach(tarjetaHtml => {
    const p = productoPorId(tarjetaHtml.dataset.id);
    tarjetaHtml.querySelector("[data-nombre]").textContent = nombreProducto(p);
    const etiqueta = tarjetaHtml.querySelector("[data-nombre-inferior]");
    if(etiqueta) etiqueta.textContent = `Talla ${tipo ? tipo.toLowerCase() : "short/calza"}`;
    const entreno = tarjetaHtml.querySelector("[data-campo=entreno]");
    tarjetaHtml.querySelector("[data-miniatura]").innerHTML =
      miniatura(p, {inferiorTipo: tipo, entreno: entreno ? entreno.value : ""});
  });
}

$("#catalogo").addEventListener("click", ev => {
  const tarjetaHtml = ev.target.closest(".producto");
  if(!tarjetaHtml) return;
  const paso = ev.target.closest("[data-paso]");
  if(paso){
    const campo = tarjetaHtml.querySelector("[data-campo=cantidad]");
    campo.value = Math.min(CATALOGO.maximo_cantidad,
                           Math.max(1, (parseInt(campo.value, 10) || 1) + Number(paso.dataset.paso)));
    return;
  }
  if(ev.target.closest(".agregar")) agregar(tarjetaHtml);
});

$("#catalogo").addEventListener("change", ev => {
  ev.target.classList.remove("invalido");
  if(ev.target.dataset.campo === "entreno") refrescarTarjetas();
});

function agregar(tarjetaHtml){
  const p = productoPorId(tarjetaHtml.dataset.id);
  const valor = campo => {
    const control = tarjetaHtml.querySelector(`[data-campo=${campo}]`);
    return control ? control.value : "";
  };
  const aviso = tarjetaHtml.querySelector(".avisoTarjeta");
  const faltan = Array.from(tarjetaHtml.querySelectorAll("select")).filter(s => !s.value);
  if(faltan.length){
    const tipo = tipoInferior();
    const que = {
      talla: cantidadPrendas(p) > 1 ? "la talla de las poleras" : "la talla de la polera",
      entreno: "si el entrenamiento es con o sin mangas",
      talla_inferior: tipo === "Calza" ? "la talla de la calza"
                    : tipo === "Short" ? "la talla del short" : "la talla del short o calza",
    };
    faltan.forEach(s => s.classList.add("invalido"));
    aviso.className = "avisoTarjeta error";
    aviso.textContent = "Elige " + faltan.map(s => que[s.dataset.campo]).join(" y ") + ".";
    faltan[0].focus();
    return;
  }
  const item = {
    producto: p.id,
    cantidad: Math.min(CATALOGO.maximo_cantidad, Math.max(1, parseInt(valor("cantidad"), 10) || 1)),
    talla: valor("talla"),
    talla_inferior: valor("talla_inferior"),
    entreno: p.entreno_fijo || valor("entreno"),
  };
  const igual = carrito.find(i => i.producto === item.producto && i.talla === item.talla &&
                                  i.talla_inferior === item.talla_inferior && i.entreno === item.entreno);
  if(igual) igual.cantidad = Math.min(CATALOGO.maximo_cantidad, igual.cantidad + item.cantidad);
  else carrito.push(item);
  tarjetaHtml.querySelector("[data-campo=cantidad]").value = 1;
  aviso.className = "avisoTarjeta ok";
  aviso.textContent = "Agregado al pedido ✓";
  setTimeout(() => { if(aviso.textContent.startsWith("Agregado")) aviso.textContent = ""; }, 2200);
  pintarCarrito();
  guardarBorrador();
}

// ----------------------------------------------------------------------
// El carrito
// ----------------------------------------------------------------------
function detalleItem(item){
  const p = productoPorId(item.producto);
  const partes = [];
  if(item.talla) partes.push(`${cantidadPrendas(p) > 1 ? "Poleras" : "Talla"} ${item.talla}`);
  if(item.entreno && !p.entreno_fijo) partes.push(`Entrenamiento ${CATALOGO.entreno[item.entreno]}`);
  if(item.talla_inferior) partes.push(`${tipoInferior() || "Short/calza"} ${item.talla_inferior}`);
  return partes.join(" · ");
}

const totalCarrito = () => carrito.reduce((suma, i) => suma + productoPorId(i.producto).precio * i.cantidad, 0);
const unidades = () => carrito.reduce((suma, i) => suma + i.cantidad, 0);

function pintarCarrito(){
  carrito = carrito.filter(i => productoPorId(i.producto));
  $("#carrito").innerHTML = !carrito.length
    ? `<p class="vacio">Todavía no agregas artículos. Elígelos en el paso 3.</p>`
    : carrito.map((item, i) => {
        const p = productoPorId(item.producto);
        return `<div class="linea">
          <div class="que"><strong>${esc(nombreProducto(p))}</strong><small>${esc(detalleItem(item))}</small></div>
          <span class="cantidad chica">
            <button type="button" data-accion="menos" data-i="${i}" aria-label="Uno menos">−</button>
            <span>${item.cantidad}</span>
            <button type="button" data-accion="mas" data-i="${i}" aria-label="Uno más">+</button>
          </span>
          <span class="subtotal">${pesos(p.precio * item.cantidad)}</span>
          <button type="button" class="quitar" data-accion="quitar" data-i="${i}"
                  aria-label="Quitar ${esc(nombreProducto(p))}">✕</button>
        </div>`;
      }).join("");
  const total = totalCarrito();
  $("#total").textContent = pesos(total);
  $("#montoTransferir").textContent = pesos(total);
  $("#montoLink").textContent = pesos(total);
  $("#btnEnviar").textContent = total ? `Enviar pedido · ${pesos(total)}` : "Enviar pedido";
  const n = unidades();
  $("#barraCantidad").textContent = `${n} ${n === 1 ? "artículo" : "artículos"}`;
  $("#barraMonto").textContent = pesos(total);
  pintarBarra();
}

$("#carrito").addEventListener("click", ev => {
  const boton = ev.target.closest("[data-accion]");
  if(!boton) return;
  const item = carrito[Number(boton.dataset.i)];
  if(!item) return;
  if(boton.dataset.accion === "quitar") carrito.splice(Number(boton.dataset.i), 1);
  if(boton.dataset.accion === "mas") item.cantidad = Math.min(CATALOGO.maximo_cantidad, item.cantidad + 1);
  if(boton.dataset.accion === "menos"){
    if(item.cantidad > 1) item.cantidad -= 1;
    else carrito.splice(Number(boton.dataset.i), 1);
  }
  pintarCarrito();
  guardarBorrador();
});

// ----------------------------------------------------------------------
// Jugador: categoria, numero y la espalda de muestra
// ----------------------------------------------------------------------
function pintarPrevia(){
  const numero = $("#numero").value.trim();
  const nombre = $("#nombrePolera").value.trim();
  $("#previaEspalda").innerHTML = polera({colores: COLORES.local, espalda: true,
                                          numero: numero || "00", nombre: nombre || "APELLIDO"});
  $("#contadorNombre").textContent = `${nombre.length}/${CATALOGO.largo_nombre}`;
}

// En mayusculas mientras se escribe, sin mover el cursor al final
$("#nombrePolera").addEventListener("input", ev => {
  const campo = ev.target;
  const inicio = campo.selectionStart, fin = campo.selectionEnd;
  campo.value = campo.value.toLocaleUpperCase("es-CL");
  try{ campo.setSelectionRange(inicio, fin); }catch(_){}
  pintarPrevia();
});
$("#numero").addEventListener("input", () => { pintarPrevia(); revisarNumero(); });

function alCambiarCategoria(){
  const forzado = esMenorPorCategoria();
  $("#menor").disabled = forzado;
  if(forzado) $("#menor").checked = true;
  $("#filaMenor").classList.toggle("forzado", forzado);
  $("#camposApoderado").hidden = !$("#menor").checked;
  refrescarTarjetas();
  pintarCarrito();
  revisarNumero();
}
$("#categoria").addEventListener("change", alCambiarCategoria);
$("#menor").addEventListener("change", () => { $("#camposApoderado").hidden = !$("#menor").checked; });

// Si el numero ya lo pidio otra persona de la misma categoria se avisa, pero
// no se impide: los numeros los define el entrenador.
const ocupados = {};
async function revisarNumero(){
  const caja = $("#avisoNumero");
  const r = rama(), c = categoria(), n = parseInt($("#numero").value, 10);
  if(!r || !c || !(n >= 1 && n <= CATALOGO.maximo_numero)){ caja.hidden = true; return; }
  const clave = `${r}|${c}`;
  if(!(clave in ocupados)){
    const resp = await pedirApi(`/api/tienda/numeros?rama=${encodeURIComponent(r)}&categoria=${encodeURIComponent(c)}`);
    ocupados[clave] = resp.ok ? resp.ocupados : [];
  }
  // mientras se preguntaba pudo cambiar la categoria o el numero
  if(clave !== `${rama()}|${categoria()}` || n !== parseInt($("#numero").value, 10)) return;
  const repetido = ocupados[clave].includes(n);
  caja.hidden = !repetido;
  caja.textContent = repetido
    ? `El ${n} ya aparece en otro pedido de ${c} ${r}. Puedes pedirlo igual: los números los define el entrenador.`
    : "";
}

// ----------------------------------------------------------------------
// El pago y el comprobante
// ----------------------------------------------------------------------
function pintarMedio(){
  const link = medio() === "link";
  $("#pagoTransferencia").hidden = link;
  $("#pagoLink").hidden = !link;
  $("#tituloSubida").textContent = comprobante ? "Cambiar el comprobante"
    : link ? "Adjuntar el comprobante (opcional)" : "Adjuntar el comprobante";
}
$$("input[name=medio]").forEach(r => r.addEventListener("change", () => { pintarMedio(); guardarBorrador(); }));

const TIPO_POR_EXTENSION = {jpg: "image/jpeg", jpeg: "image/jpeg", png: "image/png", webp: "image/webp",
                            heic: "image/heic", heif: "image/heif", pdf: "application/pdf"};

function tipoDe(archivo){
  const tipo = (archivo.type || "").toLowerCase();
  if(CATALOGO.tipos_comprobante.includes(tipo)) return tipo;
  return TIPO_POR_EXTENSION[(archivo.name.split(".").pop() || "").toLowerCase()] || tipo;
}

// Una foto de celular pesa 3 o 4 MB y para leer un comprobante sobra con una
// de 2000 px. Achicarla aca hace la subida mucho mas rapida con datos moviles.
async function achicar(archivo, tipo){
  if(!["image/jpeg", "image/png", "image/webp"].includes(tipo) || archivo.size < 1.5e6)
    return {blob: archivo, tipo};
  try{
    const imagen = await createImageBitmap(archivo);
    const escala = Math.min(1, 2000 / Math.max(imagen.width, imagen.height));
    const lienzo = document.createElement("canvas");
    lienzo.width = Math.round(imagen.width * escala);
    lienzo.height = Math.round(imagen.height * escala);
    const contexto = lienzo.getContext("2d");
    contexto.fillStyle = "#fff";              // una captura con transparencia no queda negra
    contexto.fillRect(0, 0, lienzo.width, lienzo.height);
    contexto.drawImage(imagen, 0, 0, lienzo.width, lienzo.height);
    const blob = await new Promise(listo => lienzo.toBlob(listo, "image/jpeg", 0.85));
    if(blob && blob.size < archivo.size) return {blob, tipo: "image/jpeg"};
  }catch(_){ /* el navegador no la sabe abrir: va como vino */ }
  return {blob: archivo, tipo};
}

$("#archivo").addEventListener("change", async ev => {
  const archivo = ev.target.files && ev.target.files[0];
  ev.target.value = "";                 // asi elegir el mismo archivo de nuevo vuelve a disparar
  if(!archivo) return;
  const tipo = tipoDe(archivo);
  if(!CATALOGO.tipos_comprobante.includes(tipo))
    return mostrar("El comprobante tiene que ser una foto (JPG, PNG, HEIC) o un PDF.", false);
  if(archivo.size > CATALOGO.maximo_comprobante)
    return mostrar("El comprobante pesa más de 10 MB. Prueba con una captura de pantalla.", false);
  mostrar("", true);
  const listo = await achicar(archivo, tipo);
  comprobante = {...listo, nombre: archivo.name, clave: ""};
  pintarComprobante();
});

function pintarComprobante(){
  const caja = $("#previaArchivo");
  $("#zonaSubida").classList.toggle("conArchivo", !!comprobante);
  $("#zonaSubida").classList.remove("invalido");
  pintarMedio();
  if(!comprobante){ caja.hidden = true; caja.innerHTML = ""; return; }
  const esImagen = comprobante.tipo.startsWith("image/") && !/hei[cf]/.test(comprobante.tipo);
  const tamano = comprobante.blob.size > 1e6
    ? (comprobante.blob.size / 1048576).toFixed(1) + " MB"
    : Math.max(1, Math.round(comprobante.blob.size / 1024)) + " KB";
  caja.hidden = false;
  caja.innerHTML = `${esImagen ? `<img alt="Vista previa del comprobante" src="${URL.createObjectURL(comprobante.blob)}">`
                                : `<span class="icono" aria-hidden="true">📄</span>`}
    <span class="que"><strong>${esc(comprobante.nombre)}</strong><small>${tamano}</small></span>
    <button type="button" class="tenue" id="btnQuitarArchivo">Quitar</button>`;
  $("#btnQuitarArchivo").addEventListener("click", () => { comprobante = null; pintarComprobante(); });
}

async function subirComprobante(){
  if(comprobante.clave) return comprobante.clave;      // ya subido en un intento anterior
  const permiso = await pedirApi("/api/tienda/subida",
                                 {datos: {tipo: comprobante.tipo, tamano: comprobante.blob.size}});
  if(!permiso.ok) throw new Error(permiso.mensaje || "No se pudo preparar la subida del comprobante.");
  let respuesta;
  try{
    if(permiso.modo === "s3"){
      // derecho al bucket: los campos firmados primero y el archivo al final
      const formulario = new FormData();
      Object.entries(permiso.campos).forEach(([campo, valor]) => formulario.append(campo, valor));
      formulario.append("file", comprobante.blob, comprobante.nombre);
      respuesta = await fetch(permiso.url, {method: "POST", body: formulario});
    }else{
      respuesta = await fetch(permiso.url, {method: "PUT", body: comprobante.blob,
                                            headers: {"Content-Type": comprobante.tipo}});
    }
  }catch(_){
    throw new Error("No se pudo subir el comprobante. Revisa tu conexión e intenta de nuevo.");
  }
  if(!respuesta.ok)
    throw new Error(`No se pudo subir el comprobante (${respuesta.status}). Intenta de nuevo.`);
  comprobante.clave = permiso.clave;
  return permiso.clave;
}

// ----------------------------------------------------------------------
// Revisar y enviar
// ----------------------------------------------------------------------
const NOMBRE_POLERA = /^\p{L}+(?:(?:\. ?|[ '\-])\p{L}+)*\.?$/u;

function validar(){
  const falta = (mensaje, campo) => ({mensaje, campo});
  const digitos = valor => valor.replace(/\D/g, "").length;
  if($("#nombre").value.trim().length < 3) return falta("Falta el nombre completo del jugador o jugadora.", $("#nombre"));
  if(!$("#categoria").value) return falta("Elige la categoría del club.", $("#categoria"));
  const numero = Number($("#numero").value);
  if(!Number.isInteger(numero) || numero < 1 || numero > CATALOGO.maximo_numero)
    return falta(`El número tiene que ir de 1 a ${CATALOGO.maximo_numero}.`, $("#numero"));
  const polera = $("#nombrePolera").value.trim();
  if(!polera) return falta("Falta el nombre que va en la polera.", $("#nombrePolera"));
  if(!NOMBRE_POLERA.test(polera))
    return falta("El nombre de la polera solo puede tener letras (con tildes y ñ), espacios, guion o apóstrofo.", $("#nombrePolera"));
  if(!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test($("#correo").value.trim()))
    return falta("Revisa el correo: no parece un correo válido.", $("#correo"));
  if(digitos($("#telefono").value) < 8 || digitos($("#telefono").value) > 15)
    return falta("Revisa el teléfono: tiene que tener entre 8 y 15 dígitos.", $("#telefono"));
  if($("#menor").checked){
    if($("#apoderadoNombre").value.trim().length < 3)
      return falta("Falta el nombre del apoderado(a).", $("#apoderadoNombre"));
    const d = digitos($("#apoderadoTelefono").value);
    if(d < 8 || d > 15) return falta("Revisa el teléfono del apoderado(a).", $("#apoderadoTelefono"));
  }
  if(!carrito.length) return falta("El pedido está vacío: agrega al menos un artículo.", $("#catalogo"));
  if(medio() === "transferencia" && !comprobante)
    return falta("Falta adjuntar el comprobante de la transferencia.", $("#zonaSubida"));
  return null;
}

function armarPedido(claveComprobante){
  return {
    jugador: {nombre: $("#nombre").value, rama: rama(), categoria: categoria(),
              numero: $("#numero").value, nombre_polera: $("#nombrePolera").value},
    contacto: {correo: $("#correo").value, telefono: $("#telefono").value,
               menor: $("#menor").checked,
               apoderado_nombre: $("#apoderadoNombre").value,
               apoderado_telefono: $("#apoderadoTelefono").value},
    items: carrito.map(i => ({producto: i.producto, cantidad: i.cantidad, talla: i.talla,
                              talla_inferior: i.talla_inferior, entreno: i.entreno})),
    total_visto: totalCarrito(),
    pago: {medio: medio(), comprobante: claveComprobante},
    sitio_web: $("#sitioWeb").value,
  };
}

function mostrar(texto, ok){
  const caja = $("#mensaje");
  caja.hidden = !texto;
  caja.textContent = texto || "";
  caja.className = "mensaje" + (texto ? (ok ? " ok" : " error") : "");
}

let enviando = false;
$("#formulario").addEventListener("submit", async ev => {
  ev.preventDefault();
  if(enviando) return;
  const error = validar();
  if(error){
    mostrar(error.mensaje, false);
    if(error.campo){
      error.campo.classList.add("invalido");
      error.campo.scrollIntoView({behavior: "smooth", block: "center"});
      if(error.campo.focus) error.campo.focus({preventScroll: true});
    }
    return;
  }
  enviando = true;
  $("#btnEnviar").disabled = true;
  try{
    let clave = "";
    if(comprobante){
      mostrar("Subiendo el comprobante…", true);
      clave = await subirComprobante();
    }
    mostrar("Enviando el pedido…", true);
    const r = await pedirApi("/api/tienda/pedido", {datos: armarPedido(clave)});
    if(!r.ok) throw new Error(r.mensaje || "No se pudo enviar el pedido.");
    confirmar(r);
  }catch(e){
    mostrar(e.message || "No se pudo enviar el pedido. Intenta de nuevo.", false);
  }finally{
    enviando = false;
    $("#btnEnviar").disabled = false;
  }
});

// cualquier campo que se corrige deja de estar marcado
document.addEventListener("input", ev => ev.target.classList && ev.target.classList.remove("invalido"));
document.addEventListener("change", ev => ev.target.classList && ev.target.classList.remove("invalido"));

function confirmar(respuesta){
  $("#codigoPedido").textContent = respuesta.codigo;
  $("#resumenEnviado").innerHTML = respuesta.items.map(t => `<li>${esc(t)}</li>`).join("");
  $("#totalEnviado").textContent = pesos(respuesta.total);
  $("#formulario").hidden = true;
  $("#confirmacion").hidden = false;
  $("#barraTotal").hidden = true;
  mostrar("", true);
  // se queda el contacto (sirve para pedir para un hermano); lo demas se va
  carrito = [];
  comprobante = null;
  ["nombre", "numero", "nombrePolera"].forEach(id => { $("#" + id).value = ""; });
  $("#categoria").value = "";
  guardarBorrador();
  window.scrollTo({top: 0, behavior: "smooth"});
}

$("#btnOtro").addEventListener("click", () => {
  $("#confirmacion").hidden = true;
  $("#formulario").hidden = false;
  alCambiarCategoria();
  pintarPrevia();
  pintarComprobante();
  pintarCarrito();
  window.scrollTo({top: 0, behavior: "smooth"});
  $("#nombre").focus({preventScroll: true});
});

// ----------------------------------------------------------------------
// El borrador en el navegador
// ----------------------------------------------------------------------
const CAMPOS_BORRADOR = ["nombre", "categoria", "numero", "nombrePolera", "correo", "telefono",
                         "apoderadoNombre", "apoderadoTelefono"];

function guardarBorrador(){
  const datos = {carrito, medio: medio(), menor: $("#menor").checked};
  CAMPOS_BORRADOR.forEach(id => { datos[id] = $("#" + id).value; });
  try{ localStorage.setItem(BORRADOR, JSON.stringify(datos)); }catch(_){}
}

function restaurarBorrador(){
  let datos = null;
  try{ datos = JSON.parse(localStorage.getItem(BORRADOR) || "null"); }catch(_){}
  if(!datos) return;
  CAMPOS_BORRADOR.forEach(id => { if(typeof datos[id] === "string") $("#" + id).value = datos[id]; });
  if(!$("#categoria").value) $("#categoria").value = "";      // una categoria que ya no existe
  $("#menor").checked = !!datos.menor;
  carrito = Array.isArray(datos.carrito) ? datos.carrito.filter(i => i && productoPorId(i.producto)) : [];
  const radio = document.querySelector(`input[name=medio][value="${datos.medio}"]`);
  if(radio && !radio.disabled) radio.checked = true;
}

let pausa = null;
$("#formulario").addEventListener("input", () => { clearTimeout(pausa); pausa = setTimeout(guardarBorrador, 400); });
$("#formulario").addEventListener("change", () => guardarBorrador());

// ----------------------------------------------------------------------
// La barra del total en el celular: se ve mientras haya algo en el pedido y
// el pago todavia no este en pantalla
// ----------------------------------------------------------------------
let pagoEnPantalla = false;
function pintarBarra(){
  $("#barraTotal").hidden = !carrito.length || pagoEnPantalla || !$("#confirmacion").hidden;
}
if("IntersectionObserver" in window){
  new IntersectionObserver(entradas => {
    pagoEnPantalla = entradas.some(e => e.isIntersecting);
    pintarBarra();
  }, {threshold: 0.05}).observe($("#paso-pago"));
}
$("#btnIrAPagar").addEventListener("click", () =>
  $("#resumen").scrollIntoView({behavior: "smooth", block: "start"}));

iniciar();
