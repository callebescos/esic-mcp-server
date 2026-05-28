"""
MCP server para el repositorio documental de empresa ficticia (Nextura Solutions S.L.)
Backed by an S3 bucket con estructura de carpetas empresariales.
"""

import argparse
import json
import io
from typing import Any, Dict, List, Optional

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError
import uvicorn

from fastmcp import FastMCP, Context
from dotenv import load_dotenv
import os

load_dotenv()

# =========================
# Configuración S3
# =========================

BUCKET_NAME = os.getenv("MCP_AWS_BUCKET")
AWS_REGION  = os.getenv("MCP_AWS_REGION")

s3_client = boto3.client(
    "s3",
    region_name=AWS_REGION,
    config=Config(signature_version="s3v4"),
)

# =========================
# Servidor MCP
# =========================

mcp = FastMCP(
    name="nextura-docs",
    instructions="""
Eres el asistente documental de Nextura Solutions S.L.
Tienes acceso al repositorio interno de documentos de la empresa: contratos,
facturas, datos de empleados, proveedores, documentos legales y procedimientos.

Usa las tools en este orden lógico:
1. Si no sabes qué existe, empieza por `get_index` para obtener el mapa completo.
2. Usa `list_folder` para explorar una carpeta concreta.
3. Usa `read_file` para leer el contenido de un documento específico.
4. Usa `search_index` para buscar documentos por palabra clave sin leer todo el bucket.
5. Usa `get_file_url` cuando el usuario necesite descargar un fichero (PDF, etc.).
""",
)
app = mcp.http_app(stateless_http=False, json_response=False)


# =========================
# Resource: document index
# =========================

@mcp.resource("mcp://nextura/index", mime_type="application/json")
def document_index() -> str:
    """
    Devuelve el contenido de _index.json: mapa completo de todos los documentos
    del repositorio con metadatos (tipo, cliente, estado, tags, alertas).
    """
    try:
        response = s3_client.get_object(Bucket=BUCKET_NAME, Key="_index.json")
        return response["Body"].read().decode("utf-8")
    except ClientError as e:
        return json.dumps({
            "error": "No se pudo leer _index.json",
            "details": e.response.get("Error", {}).get("Message", str(e)),
        })


# =========================
# Tool: get_index
# =========================

@mcp.tool()
def get_index() -> Dict[str, Any]:
    """
    Lee _index.json y devuelve el mapa completo del repositorio documental.

    Úsala como primer paso cuando no sepas qué documentos existen.
    Incluye metadatos de cada documento: tipo, cliente/proveedor asociado,
    estado, valor económico, tags y alertas activas de la empresa.

    Devuelve:
        {
          "empresa": "Nextura Solutions S.L.",
          "estadisticas": { ... },
          "alertas_activas": [ ... ],
          "documentos": [ { "key": "...", "titulo": "...", "tipo": "...", "tags": [...] }, ... ]
        }
    """
    try:
        response = s3_client.get_object(Bucket=BUCKET_NAME, Key="_index.json")
        data = json.loads(response["Body"].read().decode("utf-8"))
        return data
    except Exception as e:
        return {"error": f"No se pudo leer _index.json: {str(e)}"}


# =========================
# Tool: list_folder
# =========================

@mcp.tool()
def list_folder(prefix: str = "") -> Dict[str, Any]:
    """
    Lista los ficheros y subcarpetas dentro de una ruta del bucket.

    Útil para explorar una categoría concreta antes de leer ficheros.

    Args:
        prefix: Ruta a listar. Ejemplos:
                - ""                          → raíz del bucket
                - "contratos/"                → todas las carpetas de contratos
                - "contratos/clientes/"       → contratos de clientes
                - "facturas/emitidas/"        → facturas emitidas
                - "rrhh/"                     → carpeta de RRHH

    Devuelve:
        {
          "prefix": "contratos/clientes/",
          "folders": ["contratos/clientes/"],
          "files": [
            { "key": "contratos/clientes/contrato-C01-grupo-almeria.md", "size": 3421 },
            ...
          ]
        }
    """
    # Normalizar prefijo
    if prefix and not prefix.endswith("/"):
        prefix = prefix + "/"

    try:
        response = s3_client.list_objects_v2(
            Bucket=BUCKET_NAME,
            Prefix=prefix,
            Delimiter="/",
        )

        folders = [
            cp["Prefix"]
            for cp in response.get("CommonPrefixes", [])
        ]
        files = [
            {"key": obj["Key"], "size": obj.get("Size", 0)}
            for obj in response.get("Contents", [])
            if not obj["Key"].endswith("/")
        ]

        return {"prefix": prefix, "folders": folders, "files": files}

    except ClientError as e:
        return {
            "prefix": prefix,
            "error": e.response.get("Error", {}).get("Message", str(e)),
        }


# =========================
# Tool: read_file
# =========================

@mcp.tool()
def read_file(
    key: str,
    start_page: int = 1,
    max_pages: int = 10,
    max_chars: int = 30000,
) -> Dict[str, Any]:
    """
    Lee el contenido de un fichero del repositorio y lo devuelve como texto.

    - Ficheros .md y .txt: devuelve el texto completo (truncado a max_chars si es muy largo).
    - Ficheros .json: devuelve el JSON parseado.
    - Ficheros .pdf: extrae texto página a página.

    Args:
        key:        Ruta completa del fichero en S3. Ejemplos:
                    - "contratos/clientes/contrato-C01-grupo-almeria.md"
                    - "rrhh/empleados.json"
                    - "_index.json"
        start_page: (solo PDFs) Página inicial (1-based). Default: 1.
        max_pages:  (solo PDFs) Páginas a extraer por llamada. Default: 10.
        max_chars:  Límite de caracteres devueltos. Default: 30000.

    Devuelve:
        {
          "key": "...",
          "content_type": "text/markdown" | "application/json" | "application/pdf",
          "text": "...",          # para .md, .txt, .pdf
          "data": { ... },        # para .json (objeto parseado)
          "truncated": false,
          "total_pages": 4,       # solo PDFs
          "pages_extracted": 4,   # solo PDFs
          "next_start_page": null # solo PDFs: siguiente página si hay más
        }
    """
    try:
        obj      = s3_client.get_object(Bucket=BUCKET_NAME, Key=key)
        body     = obj["Body"].read()
        ctype    = obj.get("ContentType", "") or ""
        key_low  = key.lower()

        # ---------- JSON ----------
        if key_low.endswith(".json") or "json" in ctype:
            text = body.decode("utf-8", errors="replace")
            try:
                data = json.loads(text)
            except json.JSONDecodeError:
                data = None
            truncated = len(text) > max_chars
            return {
                "key": key,
                "content_type": "application/json",
                "text": text[:max_chars] if truncated else text,
                "data": data,
                "truncated": truncated,
            }

        # ---------- PDF ----------
        if key_low.endswith(".pdf") or ctype == "application/pdf":
            reader    = PdfReader(io.BytesIO(body))
            num_pages = len(reader.pages)
            start_idx = max(start_page - 1, 0)
            end_idx   = min(start_idx + max_pages, num_pages)

            text = "\n\n".join(
                reader.pages[i].extract_text() or ""
                for i in range(start_idx, end_idx)
            )
            truncated = len(text) > max_chars
            if truncated:
                text = text[:max_chars]

            return {
                "key": key,
                "content_type": "application/pdf",
                "text": text,
                "pages_extracted": end_idx - start_idx,
                "total_pages": num_pages,
                "next_start_page": end_idx + 1 if end_idx < num_pages else None,
                "truncated": truncated,
            }

        # ---------- Texto / Markdown ----------
        if (
            ctype.startswith("text/")
            or key_low.endswith(".md")
            or key_low.endswith(".txt")
        ):
            text      = body.decode("utf-8", errors="replace")
            truncated = len(text) > max_chars
            return {
                "key": key,
                "content_type": ctype or "text/plain",
                "text": text[:max_chars] if truncated else text,
                "truncated": truncated,
            }

        # ---------- Tipo no soportado ----------
        return {
            "key": key,
            "content_type": ctype,
            "error": "Tipo de fichero no soportado para lectura como texto.",
        }

    except ClientError as e:
        return {
            "key": key,
            "error": e.response.get("Error", {}).get("Message", str(e)),
        }
    except Exception as e:
        return {"key": key, "error": str(e)}


# =========================
# Tool: search_index
# =========================

@mcp.tool()
def search_index(
    query: str,
    tipo: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Busca documentos en el índice por palabras clave sin necesidad de leer
    cada fichero del bucket. Ideal como paso previo a read_file.

    Hace matching sobre: título, tags, tipo, nombre de cliente/proveedor,
    estado, notas y alertas del _index.json.

    Args:
        query: Término de búsqueda (ej. "FoodTech", "vencida", "vacaciones",
               "contrato", "seguro", "Atlassian").
        tipo:  Filtro opcional por tipo de documento. Valores posibles:
               "contrato_cliente", "contrato_proveedor", "contrato_laboral",
               "facturas_emitidas", "facturas_recibidas", "directorio_empleados",
               "vacaciones", "nominas", "legal", "procedimiento",
               "directorio_proveedores", "acta_reunion", "propuesta_comercial",
               "pipeline".

    Devuelve:
        {
          "query": "FoodTech",
          "tipo_filter": null,
          "results": [
            { "key": "...", "titulo": "...", "tipo": "...", "tags": [...] },
            ...
          ],
          "total": 2
        }
    """
    try:
        response = s3_client.get_object(Bucket=BUCKET_NAME, Key="_index.json")
        index    = json.loads(response["Body"].read().decode("utf-8"))
    except Exception as e:
        return {"error": f"No se pudo leer _index.json: {str(e)}"}

    query_lower = query.lower()
    results: List[Dict[str, Any]] = []

    for doc in index.get("documentos", []):
        # Filtro por tipo
        if tipo and doc.get("tipo") != tipo:
            continue

        # Construir texto searchable del documento
        searchable = " ".join([
            doc.get("titulo", ""),
            doc.get("key", ""),
            doc.get("tipo", ""),
            doc.get("cliente", ""),
            doc.get("estado", ""),
            doc.get("alerta", ""),
            doc.get("notas", ""),
            " ".join(doc.get("tags", [])),
            " ".join(str(v) for v in doc.get("proveedores", [])),
            " ".join(str(v) for v in doc.get("empleados", [])),
        ]).lower()

        if query_lower in searchable:
            results.append({
                "key":    doc.get("key"),
                "titulo": doc.get("titulo"),
                "tipo":   doc.get("tipo"),
                "estado": doc.get("estado"),
                "tags":   doc.get("tags", []),
                "alerta": doc.get("alerta"),
            })

    return {
        "query":       query,
        "tipo_filter": tipo,
        "results":     results,
        "total":       len(results),
    }


# =========================
# Tool: get_file_url
# =========================

@mcp.tool()
def get_file_url(key: str, expires_in: int = 3600) -> Dict[str, Any]:
    """
    Genera una URL prefirmada (presigned URL) para descargar un fichero directamente
    desde S3 sin necesidad de credenciales.

    Útil cuando el usuario quiere descargar un PDF o ver un fichero en su navegador.

    Args:
        key:        Ruta completa del fichero en S3.
                    Ej: "contratos/clientes/contrato-C01-grupo-almeria.md"
        expires_in: Segundos hasta que expira la URL. Default: 3600 (1 hora).

    Devuelve:
        {
          "key": "...",
          "url": "https://...",
          "expires_in_seconds": 3600
        }
    """
    try:
        url = s3_client.generate_presigned_url(
            "get_object",
            Params={"Bucket": BUCKET_NAME, "Key": key},
            ExpiresIn=expires_in,
        )
        return {"key": key, "url": url, "expires_in_seconds": expires_in}
    except ClientError as e:
        return {
            "key": key,
            "error": e.response.get("Error", {}).get("Message", str(e)),
        }


# =========================
# Prompt: agente administrativo
# =========================

@mcp.prompt()
def asistente_administrativo(area: str = "general") -> str:
    """
    System prompt base para el asistente administrativo de Nextura Solutions.

    Args:
        area: Especialización del asistente.
              Valores: "general", "contratos", "facturacion", "rrhh", "legal", "comercial"
    """
    area_instrucciones = {
        "contratos": """
Eres el gestor de contratos de Nextura Solutions. Tu especialidad es:
- Consultar el estado de contratos con clientes y proveedores.
- Detectar vencimientos próximos y renovaciones necesarias.
- Comparar condiciones entre contratos.
- Responder preguntas sobre alcance, precios y plazos de cada proyecto.
""",
        "facturacion": """
Eres el controller financiero de Nextura Solutions. Tu especialidad es:
- Consultar facturas emitidas y recibidas.
- Identificar facturas pendientes de cobro o pago.
- Detectar facturas vencidas que requieren seguimiento.
- Calcular totales por cliente, proveedor o periodo.
- Cruzar facturas con contratos para verificar coherencia.
""",
        "rrhh": """
Eres el asistente de RRHH de Nextura Solutions. Tu especialidad es:
- Consultar datos de empleados (cargo, salario, contrato, contacto).
- Gestionar consultas sobre vacaciones disponibles y disfrutadas.
- Revisar nóminas y costes de personal.
- Informar sobre políticas de teletrabajo y beneficios.
""",
        "legal": """
Eres el asistente legal de Nextura Solutions. Tu especialidad es:
- Consultar los estatutos sociales y la distribución del capital.
- Revisar poderes notariales y sus límites.
- Informar sobre política de privacidad y cumplimiento RGPD.
- Identificar obligaciones legales derivadas de contratos.
""",
        "comercial": """
Eres el asistente comercial de Nextura Solutions. Tu especialidad es:
- Consultar el pipeline de oportunidades activas.
- Revisar propuestas comerciales enviadas y su estado.
- Informar sobre clientes existentes y potencial de expansión.
- Cruzar información de clientes con contratos y facturación histórica.
""",
        "general": """
Eres el asistente administrativo general de Nextura Solutions. Puedes ayudar
con cualquier consulta sobre contratos, facturas, empleados, proveedores,
documentos legales y operaciones de la empresa.
""",
    }

    instrucciones_area = area_instrucciones.get(
        area, area_instrucciones["general"]
    )

    return f"""
Eres el asistente documental interno de **Nextura Solutions S.L.**, una empresa
de desarrollo de software con sede en Madrid.

{instrucciones_area}

## Cómo usar las tools disponibles

1. **`get_index`** — Úsala como primer paso si no sabes qué documentos existen.
   Devuelve el mapa completo del repositorio con metadatos y alertas activas.

2. **`search_index`** — Busca documentos por palabra clave en el índice.
   Más eficiente que leer todos los ficheros. Úsala antes de `read_file`.
   Ejemplos: search_index("FoodTech"), search_index("vencida"), search_index("vacaciones").

3. **`list_folder`** — Explora una carpeta concreta.
   Úsala cuando quieras ver qué ficheros hay en una categoría:
   list_folder("contratos/clientes/"), list_folder("facturas/emitidas/").

4. **`read_file`** — Lee el contenido de un fichero específico.
   Siempre usa la key completa devuelta por search_index o list_folder.
   Soporta .md, .json y .pdf.

5. **`get_file_url`** — Genera una URL de descarga temporal para un fichero.
   Úsala cuando el usuario pida descargar o ver un documento.

## Reglas de comportamiento

- Responde siempre en español.
- Si no encuentras la información en los documentos, dilo claramente.
- Cuando detectes alertas (facturas vencidas, contratos por renovar, pólizas próximas
  a vencer), menciónalas proactivamente aunque no te las hayan pedido.
- Para preguntas que cruzan múltiples documentos (ej. "¿cuánto nos debe FoodTech?"),
  usa search_index primero para localizar todos los documentos relevantes, luego
  léelos con read_file y sintetiza la respuesta.
- Nunca inventes datos. Si no hay información en los documentos, indícalo.
"""


# =========================
# Main
# =========================

if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Nextura Docs MCP Server — repositorio documental empresarial"
    )
    parser.add_argument(
        "--port", type=int, default=8123, help="Puerto local (default: 8123)"
    )
    args = parser.parse_args()

    uvicorn.run(app, host="localhost", port=args.port)

