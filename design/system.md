# Sistema de diseño de DanStore

Dos partes: lo que **existe hoy** en el código (con su archivo de origen) y la **propuesta** para el rediseño. La propuesta no son tokens del proyecto todavía: se vuelven reales cuando se apruebe una dirección y se aplique la fase 2.

## 1. Lo que existe hoy

El proyecto no tiene variables CSS (`:root`) ni archivo de tokens. Usa los valores por defecto de Bootstrap 5.3 y colores sueltos.

### Colores encontrados

| Token | Valor | Uso | Fuente |
| --- | --- | --- | --- |
| `body background` | `#f8f9fa` | Fondo de toda la app | `static/css/styles.css` |
| `bootstrap primary` | `#0d6efd` | Botones principales, foco de selects y sliders | `static/css/styles.css` |
| `primary hover` | `#0b5ed7` | Hover de sliders | `static/css/styles.css` |
| `border` | `#dee2e6` | Bordes de imágenes y selector de color | `static/css/styles.css` |
| `azul` | `#3b82f6` | Acentos sueltos | `templates/base.html` |
| `rojo` | `#ef4444` | Alertas | `templates/base.html` |
| `gris texto` | `#6b7280` | Texto secundario | `templates/base.html` |
| `gris oscuro` | `#1f2937` | Texto fuerte | `templates/base.html` |
| `gradiente` | `#667eea` → `#764ba2` | Un fondo decorativo | `templates/base.html` |

### Tipografía encontrada

| Token | Valor | Fuente |
| --- | --- | --- |
| `body` | `'Segoe UI', Tahoma, Geneva, Verdana, sans-serif` | `static/css/styles.css` |
| `base.html` | `'Plus Jakarta Sans', sans-serif` | `templates/base.html` |

### Problemas que el rediseño resuelve

- Dos familias tipográficas distintas según la pantalla.
- Colores repetidos a mano en cada plantilla, sin nombres (azul de Bootstrap y azul de Tailwind conviven).
- `.card:hover` y `.btn:hover` mueven todo con `translateY`: las tarjetas saltan al pasar el mouse, incluso en tablas y formularios, y no respeta `prefers-reduced-motion`.
- Navegación en barra superior con muchos módulos: en el celular se vuelve un menú largo.

## 2. Propuesta (común a las tres direcciones)

Las tres direcciones comparten esta base. Cambian el color de acento, la densidad y la estructura del menú (ver cada maqueta en `design/rediseno-interfaz/`).

### Tipografía

| Token | Valor | Uso |
| --- | --- | --- |
| `--ds-font` | `system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif` | Toda la interfaz. Una sola familia. |
| `--ds-font-num` | `var(--ds-font)` con `font-variant-numeric: tabular-nums` | Precios, totales y tablas |
| `--ds-text-xs` | `0.75rem` (12 px) | Etiquetas, chips |
| `--ds-text-sm` | `0.875rem` (14 px) | Texto secundario, tablas |
| `--ds-text-md` | `1rem` (16 px) | Texto base (nunca menos en campos de formulario: evita el zoom en iPhone) |
| `--ds-text-lg` | `1.25rem` (20 px) | Títulos de tarjeta |
| `--ds-text-xl` | `1.75rem` (28 px) | Título de pantalla |
| `--ds-text-2xl` | `2.25rem` (36 px) | Totales grandes (punto de venta) |

### Espaciado (múltiplos de 4 px)

| Token | Valor |
| --- | --- |
| `--ds-space-1` | `4px` |
| `--ds-space-2` | `8px` |
| `--ds-space-3` | `12px` |
| `--ds-space-4` | `16px` |
| `--ds-space-5` | `24px` |
| `--ds-space-6` | `32px` |
| `--ds-space-7` | `48px` |

### Radios y sombras

| Token | Valor | Uso |
| --- | --- | --- |
| `--ds-radius-sm` | `8px` | Campos, chips, botones pequeños |
| `--ds-radius-md` | `12px` | Botones, tarjetas de producto |
| `--ds-radius-lg` | `16px` | Tarjetas y paneles |
| `--ds-radius-pill` | `999px` | Chips de categoría, insignias |
| `--ds-shadow-1` | `0 1px 2px rgba(15, 23, 42, .06)` | Tarjetas en reposo |
| `--ds-shadow-2` | `0 8px 24px -8px rgba(15, 23, 42, .16)` | Paneles flotantes, menús, modales |

### Neutros

| Token | Valor | Uso |
| --- | --- | --- |
| `--ds-bg` | `#F3F4F6` | Fondo de la app (gris claro) |
| `--ds-surface` | `#FFFFFF` | Tarjetas y paneles |
| `--ds-border` | `#E5E7EB` | Bordes suaves |
| `--ds-text` | `#111827` | Texto principal (contraste 16:1 sobre blanco) |
| `--ds-text-muted` | `#4B5563` | Texto secundario (7.6:1 sobre blanco) |
| `--ds-success` | `#047857` | Pagado, disponible (5.5:1) |
| `--ds-warning` | `#B45309` | Pendiente, stock bajo (5.0:1) |
| `--ds-danger` | `#B91C1C` | Error, vencido (6.5:1) |

### Acento (lo elige cada dirección)

| Dirección | `--ds-accent` | `--ds-accent-hover` | `--ds-accent-soft` | Contraste texto blanco sobre acento |
| --- | --- | --- | --- | --- |
| 01 Mostrador | `#C2410C` (naranja tostado) | `#9A3412` | `#FFF1EA` | 5.2:1 (AA) |
| 02 Sobria | `#0F766E` (verde azulado) | `#115E59` | `#E6F4F2` | 5.5:1 (AA) |
| 03 Marca de cada negocio | color de la empresa, con respaldo `#4338CA` (índigo) | 15 % más oscuro | 8 % de opacidad | se calcula; si no llega a 4.5:1 se usa texto oscuro |

### Componentes y estados

| Componente | Regla |
| --- | --- |
| Botón principal | Fondo acento, texto blanco, alto mínimo 44 px, radio md. Hover: acento oscuro. Foco: anillo de 3 px `--ds-accent` al 40 % más contorno de 2 px. Deshabilitado: 50 % de opacidad y sin puntero. Sin `translateY`. |
| Botón secundario | Fondo blanco, borde `--ds-border`, texto `--ds-text`. |
| Tarjeta | Fondo `--ds-surface`, radio lg, borde `--ds-border`, sombra 1. No se mueve al pasar el mouse; solo las tarjetas clicables cambian el borde a acento. |
| Chip de categoría | Píldora con ícono + texto. Seleccionado: fondo `--ds-accent-soft`, borde y texto acento, `aria-pressed="true"`. Se desplaza en horizontal en el celular. |
| Tarjeta de producto | Imagen 4:3 con fondo neutro, nombre (2 líneas máx.), precio grande con números tabulares, stock como insignia, botón principal de ancho completo. |
| Menú lateral | 248 px en escritorio, ícono + texto. Ítem activo: fondo `--ds-accent-soft`, texto acento y `aria-current="page"`. |
| Barra superior | Buscador global a la izquierda, avisos y usuario a la derecha. Alto 64 px. |
| Celular (≤ 576 px) | El menú lateral desaparece. Barra inferior fija con 4 accesos + "Más" (abre el menú completo en un panel). Botón principal "Vender" siempre a mano. |
| Foco visible | Todo elemento interactivo muestra foco con `:focus-visible`. Nunca `outline: none` sin reemplazo. |
| Movimiento | Transiciones de 150 ms solo en color y sombra; desactivadas con `prefers-reduced-motion: reduce`. |
| Estados vacíos | Ícono, una frase que explica qué falta y la acción para resolverlo ("Todavía no tienes productos. Crear el primero"). |
