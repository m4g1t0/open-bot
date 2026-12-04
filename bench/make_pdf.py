from reportlab.lib.pagesizes import A4
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table
from reportlab.lib.styles import getSampleStyleSheet
s = getSampleStyleSheet(); P = lambda t, st="BodyText": Paragraph(t, s[st])
doc = SimpleDocTemplate("brief.pdf", pagesize=A4)
el = [P("Brief de campaña FARO-7 — Estudio Marea", "Title"),
 P("Documento interno v2.3 · Responsable: Irene Calvo · Fecha: 2 de diciembre de 2026"),
 Spacer(1, 12),
 P("1. Objetivo", "Heading2"),
 P("Lanzar la campaña FARO-7 para aumentar la comunidad del estudio creativo. Objetivo mensual: 6.000 mensajes en la plataforma y 400 imágenes generadas. "
   "En el informe anterior se indicó que el 13 de noviembre captamos 45 usuarios nuevos; esa cifra se usó para dimensionar el presupuesto de la campaña."),
 P("2. Identidad visual", "Heading2"),
 P("Paleta oficial: azul faro #1F6F8B, arena cálida #E8D5B0, coral suave #F2766B y gris niebla #D9DEE3. El fondo debe ser siempre arena cálida o gris niebla. "
   "Relación de aspecto obligatoria para piezas de redes: 3:4 (vertical). Estilo: ilustración editorial con luz suave de atardecer, grano de película ligero y composición minimalista."),
 P("3. Restricciones", "Heading2"),
 P("Prohibido incluir texto dentro de la imagen, logotipos de terceros, manos o dedos visibles y rostros reconocibles de personas reales. "
   "Prohibido usar negro puro (#000000) y rojo saturado. Las imágenes no deben contener marcas de agua."),
 P("4. Tono de voz", "Heading2"),
 P("Cercano, curioso y directo. Tutear siempre. Frases cortas. Evitar tecnicismos y anglicismos innecesarios. Máximo un emoji por publicación."),
 P("5. Calendario", "Heading2"),
 P("Publicaciones previstas en la franja de mayor actividad de la comunidad. Revisión intermedia el 15 de diciembre y cierre de campaña el 31 de enero de 2027."),
 Spacer(1, 12),
 Table([["Entregable", "Cantidad", "Responsable"], ["Ilustraciones verticales", "12", "Marcos Ibáñez"], ["Vídeos cortos", "3", "Lucía Torres"], ["Packs temáticos", "5", "Irene Calvo"]]),
]
doc.build(el)
