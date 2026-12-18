# Contexto: Contraparte (KYB/sanciones MX)

Proyecto 9 del portafolio de Amo. Agente que revisa proveedores y clientes mexicanos contra
listas públicas: SAT 69-B, 69-B Bis y 69 (firmes, no localizados, sentencias), OFAC SDN y ONU.

## Para qué
- Concurso Cognizant Open Agentic Web Challenge (Devpost). Cierre: 11 ene 2027, 16:00 UTC
  (10:00 hora del centro de México). Premios US$10k+ (1er lugar US$5k). México es elegible.
- Portafolio para puestos de riesgo/fraude/AML y AI engineer: LangGraph, MCP, Langfuse, evals en CI.

## Estado (18 dic 2026)
- Motor Python: normalización de nombres en español, índice fonético, puntaje Dice con IDF.
  Benchmark (prueba, 3,392 consultas): recall 0.848 con 1.9% de falsas alertas; exacto 0.170;
  RapidFuzz WRatio 0.365.
- Agente LangGraph: el LLM solo puede descartar un hit con cita verificada; revisión humana con interrupt.
- MCP server (3 herramientas), CLI, evals (16 casos; gates: 0 descartes inseguros).
- CI: pytest + evals con modelo simulado + evals con qwen3:1.7b en Ollama (gratis).
- Sitio estático en site/ (motor portado a JS, 300/300 igual que Python) y red de 2 agentes Neuro SAN.
  Conformidad Cognizant: PASS (Stage 1, modo scripted).
- Workflow diario refresh-lists: baja listas, reconstruye índice y despliega a GitHub Pages.

## Pendiente de Amo
1. Hacer público el repo y activar Pages (Settings > Pages > Source: GitHub Actions).
2. Correr el workflow refresh-lists una vez (Actions > refresh-lists > Run workflow).
3. Grabar video demo de menos de 2 min (él mismo, no generado por IA) y capturas.
4. Registrar el proyecto en Devpost antes del 11 ene 2027, 16:00 UTC.

## Reglas
- Presupuesto $0. Commits como JalilSynth, sin coautores.
- Herramienta de debida diligencia, no asesoría legal.
