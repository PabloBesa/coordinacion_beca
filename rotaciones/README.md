# Rotaciones becados TMT UC

Calendario de rotaciones de los becados de Traumatología UC y formulario para solicitar cambios.

- Página: `rotaciones/index.html` (en GitHub Pages: `/coordinacion_beca/rotaciones/`).
- Datos: la pestaña "Plan publicado" de la planilla de gestión (publicada como CSV, ver `config.js`). El sistema de rotaciones la actualiza cada día hábil a las 19:13. Si no está configurada, la página usa `data/plan.json`.
- `data/reglas.json` (cupos y plantilla) y `data/sotero.json` (residentes de otras universidades en el Sótero) cambian rara vez; se actualizan a mano.
- Las solicitudes se envían por un Google Form que registra el correo verificado de quien envía.

## Agente

`tools/rot.py` valida el plan contra las reglas, muestra el calendario de un becado o de un mes y simula cambios. El skill `.claude/skills/rotaciones-tmt` le explica a Claude cómo usarlo para responder preguntas y evaluar solicitudes.

```bash
python3 rotaciones/tools/rot.py validar --desde 2027-04
python3 rotaciones/tools/rot.py becado "Nombre"
python3 rotaciones/tools/rot.py mes 2027-08
python3 rotaciones/tools/rot.py simular "Nombre|2027-08|HSR Trauma"
```

Nota: `robots.txt` solo tiene efecto en la raíz del sitio; la página igual lleva `<meta name="robots" content="noindex, nofollow">`.
