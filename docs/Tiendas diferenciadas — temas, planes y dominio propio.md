# Tiendas diferenciadas: temas, planes y dominio propio

Cada empresa tiene su tienda en `https://<dominio-del-sistema>/tienda/<slug>/`. El dominio propio todavía no está activo.
Todo lo de la tienda se configura dentro del módulo **Tienda online**, así que un plan sin ese módulo no ve ni la tienda ni sus ajustes.

## 1. Qué se puede personalizar hoy

| Qué | Opciones | Dónde se edita |
| --- | --- | --- |
| Colores | primario, fondo, cabecera y texto | Tienda online → Editor visual |
| Logo y textos de portada | logo, título, descripción, mensaje promocional y redes | Tienda online → Editor visual |
| **Tema base** | Clásico, Moderno, Minimal, Cálido | Tienda online → Diseño |
| **Tipografía** | Elegante (con serifa), Moderna, Redondeada | Tienda online → Diseño |
| **Tarjetas de producto** | Fotos grandes, Compactas, En lista | Tienda online → Diseño |
| **Portada** | Título y descripción, o Banner con imagen | Tienda online → Diseño |
| **Animaciones** | Encendidas o apagadas | Tienda online → Diseño |
| Entrega | retiro, domicilio con zonas y tarifas, cuenta obligatoria | Tienda online → Entrega |
| Horarios | los 7 días | Tienda online → Horarios |

Combinando las opciones salen 4 × 3 × 3 × 2 = **72 combinaciones**, más los colores propios.

**Cómo está hecho:**
- Los temas y las variantes son clases CSS sobre una sola plantilla. No hay plantillas duplicadas y el peso de la página no cambia.
- **Animaciones:**
  - Las tarjetas aparecen con un desvanecido.
  - El resto de la página aparece al hacer scroll, con `IntersectionObserver`.
  - Los productos tienen efecto al pasar el puntero.
  - El ícono del carrito late al agregar un producto.
  - Si el cliente activó "reducir movimiento" en su sistema (`prefers-reduced-motion: reduce`) o la tienda apagó las animaciones, todo se muestra quieto.
- El diseño prioriza el celular: la grilla pasa a 2 columnas en pantallas chicas y las tarjetas "En lista" ocupan todo el ancho.

## 2. Propuesta por plan

Es una propuesta: hoy todas las tiendas con el módulo Tienda online acceden a todas las opciones. Para limitarlas por plan hay que agregar un campo de nivel en `Plan`. Lo hago cuando lo apruebes.

| | Básico | Pro | Avanzado |
| --- | --- | --- | --- |
| Tienda online con pedidos | ✔ | ✔ | ✔ |
| Colores, logo y textos | ✔ | ✔ | ✔ |
| Temas | Clásico | Los 4 | Los 4 |
| Tipografías y variantes de tarjetas | — | ✔ | ✔ |
| Portada con banner | — | ✔ | ✔ |
| Zonas de envío | 3 | Ilimitadas | Ilimitadas |
| Dominio propio (cuando se active) | — | — | ✔ |
| Sin la marca "Tienda Oficial" del sistema | — | ✔ | ✔ |

## 3. Dominio propio: qué implicaría

El campo `AjustesTienda.dominio_personalizado` ya está en el modelo:
- valida el formato;
- no deja que dos tiendas usen el mismo dominio;
- **no se usa para enrutar**.

Para activarlo hace falta:

1. **DNS (lo hace el dueño):** un registro `CNAME` de, por ejemplo, `tienda.sunegocio.com` hacia un nombre nuestro, como `tiendas.<dominio-del-sistema>`. Un dominio raíz (`sunegocio.com`) necesita `ALIAS`/`ANAME` o el *CNAME flattening* de su proveedor de DNS.
2. **Certificado SSL:**
   - **Recomendado, Cloudflare for SaaS (Custom Hostnames).** El sistema ya está detrás de Cloudflare. Cloudflare valida el dominio del cliente, emite y renueva el certificado solo, y manda el tráfico a Render.
     - **Costo:** 100 dominios incluidos en los planes Free, Pro y Business de Cloudflare, y después **US$ 0,10 por dominio al mes** (precios de Cloudflare, consultados el 2026-12-18).
   - **Alternativa, dominios propios de Render.**
     - **Certificados:** Render crea y renueva los certificados solo.
     - **Dominios incluidos:** el plan Hobby incluye 2 por *workspace*, Pro 15 y Scale 25.
     - **Costo extra:** cada dominio adicional cuesta **US$ 0,25 al mes**.
     - **Contra:** no escala a muchas tiendas sin agregar cada dominio a mano o por API.
3. **Código:**
   - un *middleware* que, si el `Host` coincide con un `dominio_personalizado` verificado, sirva esa tienda en `/`;
   - agregar los dominios a `ALLOWED_HOSTS` de forma dinámica (o validarlos en el *middleware*);
   - ajustar `CSRF_TRUSTED_ORIGINS`;
   - un estado de verificación del dominio: pendiente, activo o con error.
4. **Sesiones:** el ingreso de clientes ya es por tienda, así que funciona igual en otro dominio. La cookie queda ligada a ese dominio.

**Costo estimado:** con Cloudflare for SaaS, US$ 0 hasta 100 tiendas con dominio propio, y después US$ 0,10 por tienda al mes. Lo puede pagar el plan Avanzado.
