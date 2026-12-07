# Restaurar la base de datos (Neon)

Lo hace el superadmin. Probado el 2026-12-05: una rama restaurada a una hora antes tenía los mismos registros que producción.

## Datos del proyecto

| | |
| --- | --- |
| Proyecto Neon | `DanStore` (`holy-bread-22313148`), en la cuenta de Neon del dueño (organización `Daraki`) |
| Rama | `production` (única) |
| Bases | `neondb` = producción · `danstore_staging` = staging |
| Rol | `neondb_owner` |
| Historial | **6 horas** (plan gratuito). Pasado ese tiempo no se puede volver atrás. |

**Nunca uses "Restore" sobre la rama `production`:** vuelve atrás las dos bases a la vez, también la de producción. Restaurá siempre creando una rama nueva.

## Si se dañan o se borran datos

1. **Anotá la hora** en que estaba bien, en UTC (Ecuador + 5 horas). Tenés como máximo 6 horas.
2. **Poné la tienda en mantenimiento** en Render (Suspend del servicio web) para que no entren datos nuevos.
3. **Creá una rama con los datos de esa hora:**
   ```bash
   neon branches create --project-id holy-bread-22313148 --name restaurada-AAAAMMDD --parent 2026-12-05T03:25:00Z
   ```
4. **Revisá que los datos estén bien** en la rama nueva: Neon Console → rama `restaurada-...` → SQL Editor → base `neondb`:
   ```sql
   SELECT count(*) FROM ventas_venta;
   SELECT max(fecha) FROM ventas_venta;
   ```
5. **Apuntá la tienda a la rama restaurada:**
   ```bash
   neon connection-string restaurada-AAAAMMDD --project-id holy-bread-22313148 --database-name neondb --role-name neondb_owner
   ```
   Copiá el resultado en Render → Environment → `DATABASE_URL` y reanudá el servicio. No lo pegues en ningún archivo del repositorio.
6. **Comprobá** que la tienda abre y que la última venta es la esperada.
7. Cuando todo esté bien, en Neon Console → rama `restaurada-...` → **Set as default**. Dejá la rama vieja unos días por si hace falta revisarla y después borrala.

## Prueba periódica (sin tocar producción)

Una vez por mes, o después de cambiar de plan:

```bash
neon branches create --project-id holy-bread-22313148 --name prueba-restauracion --parent <hace 1 hora en UTC>
```
Compará `SELECT count(*) FROM ventas_venta;` entre la rama de prueba y `production`, y borrala:
```bash
neon branches delete prueba-restauracion --project-id holy-bread-22313148
```

## Riesgos abiertos

- **6 horas es poco.** Un error que se descubre al día siguiente ya no se puede deshacer. Para más margen hay que subir de plan en Neon o agregar una copia diaria propia (`pg_dump`).
- Staging y producción comparten rama y cómputo: una carga pesada en staging también afecta a producción.
