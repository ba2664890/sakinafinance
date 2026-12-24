"""
OCR Service — SakinaFinance

Pipeline hybride production-friendly :
- PDF texte : extraction native via pypdf (rapide et fiable)
- PDF scanné / image : Gemini Vision ou OpenAI Vision si configuré
- Fallback cloud  : HuggingFace Inference API (Qwen2-VL / Pixtral)
- Fallback local  : binaire tesseract si installé sur le serveur
- Parsing métier  : facture, reçu, relevé bancaire, contrat, bulletin
"""

from __future__ import annotations

import base64
import json
import logging
import mimetypes
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from uuid import UUID

import requests
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from PIL import Image, ImageOps

try:
    from pypdf import PdfReader
except ImportError:  # pragma: no cover - depends on deployment environment
    PdfReader = None

from sakinafinance.accounting.models import Account, Invoice, InvoiceLine, Journal, Transaction, TransactionLine
from .models import DocumentOCR

logger = logging.getLogger("sakinafinance")


MONEY_RE = re.compile(
    r"(?P<amount>(?:\d{1,3}(?:[ .,\u00a0]\d{3})+|\d+)(?:[,.]\d{1,2})?)\s*(?P<currency>XOF|FCFA|CFA|EUR|USD|€|\$)?",
    re.IGNORECASE,
)
DATE_PATTERNS = [
    re.compile(r"\b(?P<d>\d{1,2})[/-](?P<m>\d{1,2})[/-](?P<y>\d{2,4})\b"),
    re.compile(r"\b(?P<y>\d{4})[/-](?P<m>\d{1,2})[/-](?P<d>\d{1,2})\b"),
]
INVOICE_NUMBER_RE = re.compile(
    r"(?:facture|invoice|n[°o]\s*facture|num[eé]ro|ref(?:erence)?)[\s:#-]{0,8}([A-Z0-9][A-Z0-9./_-]{2,})",
    re.IGNORECASE,
)
TAX_RE = re.compile(r"(?:TVA|VAT|taxe)[^\d]{0,20}(\d{1,3}(?:[ .,\u00a0]\d{3})*(?:[,.]\d{1,2})?)", re.IGNORECASE)


@dataclass
class OCRResult:
    text: str
    engine: str
    confidence: Decimal
    pages_processed: int = 0
    warnings: list[str] | None = None


class OCRService:
    """Service principal d'OCR et d'extraction structurée."""

    def __init__(self):
        self.gemini_api_key = getattr(settings, "GEMINI_API_KEY", "")
        self.gemini_model = getattr(settings, "OCR_GEMINI_MODEL", getattr(settings, "GEMINI_MODEL", "gemini-3.6-flash"))
        self.openai_api_key = getattr(settings, "OPENAI_API_KEY", "")
        self.openai_model = getattr(settings, "OCR_OPENAI_MODEL", "gpt-4o-mini")
        self.max_pages = int(getattr(settings, "OCR_MAX_PDF_PAGES", 6))
        self.min_pdf_text_chars = int(getattr(settings, "OCR_MIN_PDF_TEXT_CHARS", 160))
        self.hf_api_key = getattr(settings, "HF_API_KEY", "")
        self.hf_ocr_model = getattr(
            settings,
            "HF_OCR_MODEL",
            "Qwen/Qwen2-VL-7B-Instruct",
        )
        self.provider_order = getattr(
            settings,
            "OCR_PROVIDER_ORDER",
            ["native_pdf", "gemini_vision", "openai_vision", "huggingface_vision", "tesseract"],
        )

    def process_document(self, document: DocumentOCR | str) -> DocumentOCR:
        if not isinstance(document, DocumentOCR):
            document = DocumentOCR.objects.get(id=document)

        document.status = DocumentOCR.Status.PROCESSING
        document.error_message = ""
        document.save(update_fields=["status", "error_message"])

        tmp_file_path = None
        try:
            ext = Path(document.file.name).suffix
            if not ext and getattr(document, 'filename', ''):
                ext = Path(document.filename).suffix

            try:
                file_path = Path(document.file.path)
                if not file_path.suffix and ext:
                    # Si le fichier local n'a pas d'extension, forcer la création d'un fichier temporaire
                    raise NotImplementedError("Force temp file to add extension")
            except NotImplementedError:
                with tempfile.NamedTemporaryFile(delete=False, suffix=ext) as tmp_file:
                    with document.file.open('rb') as f:
                        shutil.copyfileobj(f, tmp_file)
                file_path = Path(tmp_file.name)
                tmp_file_path = file_path

            try:
                result = self.extract_text(file_path)
            finally:
                if tmp_file_path:
                    try:
                        tmp_file_path.unlink(missing_ok=True)
                    except OSError:
                        pass

            if not result.text.strip():
                # Fallback to manual input structure if all engines failed
                result = OCRResult(
                    text="",
                    engine="fallback:manual_input",
                    confidence=Decimal("0.00"),
                    pages_processed=1,
                    warnings=(result.warnings or []) + ["Tous les moteurs OCR ont échoué ou expiré."],
                )

            if result.engine == "fallback:manual_input":
                # Do NOT run extract_structured_data on the fallback text —
                # it would produce fake partner names, amounts and dates.
                extracted = {
                    "ocr": {
                        "engine": result.engine,
                        "pages_processed": 1,
                        "warnings": result.warnings or [],
                        "processed_at": timezone.now().isoformat(),
                    },
                    "summary": {},
                }
                document.raw_text = ""
                document.extracted_data = extracted
                document.confidence_score = Decimal("0.00")
                document.status = DocumentOCR.Status.FAILED
                document.error_message = (
                    "Extraction automatique impossible (quota API dépassé ou timeout). "
                    "Cliquez sur « Réessayer » ou saisissez les informations manuellement."
                )
                document.processed_at = timezone.now()
                document.save(
                    update_fields=[
                        "raw_text",
                        "extracted_data",
                        "confidence_score",
                        "status",
                        "error_message",
                        "processed_at",
                    ]
                )
                return document

            extracted = self.extract_structured_data(
                raw_text=result.text,
                document_type=document.document_type,
                filename=document.filename,
            )
            extracted.setdefault("ocr", {})
            extracted["ocr"].update(
                {
                    "engine": result.engine,
                    "pages_processed": result.pages_processed,
                    "warnings": result.warnings or [],
                    "processed_at": timezone.now().isoformat(),
                }
            )

            document.raw_text = result.text
            document.extracted_data = extracted
            document.confidence_score = result.confidence
            document.status = DocumentOCR.Status.EXTRACTED
            document.processed_at = timezone.now()
            document.save(
                update_fields=[
                    "raw_text",
                    "extracted_data",
                    "confidence_score",
                    "status",
                    "processed_at",
                ]
            )
            return document
        except Exception as exc:
            logger.exception("OCR processing failed for document %s", document.id)
            document.status = DocumentOCR.Status.FAILED
            document.error_message = str(exc)
            document.processed_at = timezone.now()
            document.save(update_fields=["status", "error_message", "processed_at"])
            return document

    def extract_text(self, file_path: Path) -> OCRResult:
        ext = file_path.suffix.lower()
        if ext == ".pdf":
            native = self._extract_pdf_text(file_path)
            if len(native.strip()) >= self.min_pdf_text_chars:
                return OCRResult(
                    text=native,
                    engine="native_pdf:pypdf",
                    confidence=Decimal("91.00"),
                    pages_processed=self._safe_pdf_page_count(file_path),
                )
            return self._extract_scanned_pdf(file_path, native_text=native)

        if ext in {".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp"}:
            return self._extract_image(file_path)

        if ext in {".txt", ".csv"}:
            return OCRResult(file_path.read_text(encoding="utf-8", errors="ignore"), "text_file", Decimal("98.00"), 1)

        raise ValueError(f"Format OCR non supporté : {ext or 'sans extension'}")

    def _extract_pdf_text(self, file_path: Path) -> str:
        if PdfReader is None:
            logger.warning("pypdf is not installed; native PDF extraction disabled.")
            return ""
        try:
            reader = PdfReader(str(file_path))
            texts = []
            for page in reader.pages[: self.max_pages]:
                texts.append(page.extract_text() or "")
            return "\n\n".join(t.strip() for t in texts if t.strip()).strip()
        except Exception as exc:
            logger.warning("Native PDF extraction failed for %s: %s", file_path, exc)
            return ""

    def _safe_pdf_page_count(self, file_path: Path) -> int:
        if PdfReader is None:
            return 0
        try:
            return min(len(PdfReader(str(file_path)).pages), self.max_pages)
        except Exception:
            return 0

    def _extract_scanned_pdf(self, file_path: Path, native_text: str = "") -> OCRResult:
        if not shutil.which("pdftoppm"):
            if native_text:
                return OCRResult(native_text, "native_pdf:partial", Decimal("45.00"), 1, ["pdftoppm indisponible"])
            raise ValueError("PDF scanné détecté, mais pdftoppm n'est pas installé.")

        with tempfile.TemporaryDirectory(prefix="sakina_ocr_") as tmp:
            prefix = Path(tmp) / "page"
            cmd = [
                "pdftoppm",
                "-png",
                "-r",
                "220",
                "-f",
                "1",
                "-l",
                str(self.max_pages),
                str(file_path),
                str(prefix),
            ]
            subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=90)
            images = sorted(Path(tmp).glob("page-*.png"))
            if not images:
                raise ValueError("Conversion PDF vers images échouée.")

            parts = []
            engines = []
            confidences = []
            warnings = []
            for image_path in images:
                result = self._extract_image(image_path)
                if result.text:
                    parts.append(result.text)
                engines.append(result.engine)
                confidences.append(result.confidence)
                warnings.extend(result.warnings or [])

            text = "\n\n".join(parts).strip()
            if native_text:
                text = f"{native_text}\n\n{text}".strip()
            confidence = sum(confidences, Decimal("0")) / Decimal(len(confidences) or 1)
            return OCRResult(
                text=text,
                engine="+".join(sorted(set(engines))) or "scanned_pdf",
                confidence=confidence.quantize(Decimal("0.01")),
                pages_processed=len(images),
                warnings=warnings,
            )

    def _extract_image(self, file_path: Path) -> OCRResult:
        prepared = self._prepare_image(file_path)
        warnings: list[str] = []
        try:
            if "gemini_vision" in self.provider_order and self.gemini_api_key:
                try:
                    text = self._ocr_with_gemini(prepared)
                    if text:
                        return OCRResult(text=text, engine=f"gemini:{self.gemini_model}", confidence=Decimal("88.00"), pages_processed=1)
                except Exception as exc:
                    logger.warning("Gemini Vision provider error: %s", exc)
                    warnings.append(f"Gemini error: {exc}")
                else:
                    warnings.append("Gemini Vision n'a pas retourné de texte.")

            if "openai_vision" in self.provider_order and self.openai_api_key:
                try:
                    text = self._ocr_with_openai(prepared)
                    if text:
                        return OCRResult(text=text, engine=f"openai:{self.openai_model}", confidence=Decimal("86.00"), pages_processed=1)
                except Exception as exc:
                    logger.warning("OpenAI Vision provider error: %s", exc)
                    warnings.append(f"OpenAI error: {exc}")
                else:
                    warnings.append("OpenAI Vision n'a pas retourné de texte.")

            if "huggingface_vision" in self.provider_order and self.hf_api_key:
                try:
                    text = self._ocr_with_huggingface(prepared)
                    if text:
                        return OCRResult(text=text, engine=f"huggingface:{self.hf_ocr_model}", confidence=Decimal("82.00"), pages_processed=1)
                except Exception as exc:
                    logger.warning("HuggingFace Vision provider error: %s", exc)
                    warnings.append(f"HuggingFace error: {exc}")
                else:
                    warnings.append("HuggingFace Vision n'a pas retourné de texte.")

            if "tesseract" in self.provider_order and shutil.which("tesseract"):
                try:
                    text = self._ocr_with_tesseract(prepared)
                    if text:
                        return OCRResult(text=text, engine="tesseract:local", confidence=Decimal("76.00"), pages_processed=1)
                except Exception as exc:
                    logger.warning("Tesseract provider error: %s", exc)
                    warnings.append(f"Tesseract error: {exc}")
                else:
                    warnings.append("Tesseract n'a pas retourné de texte.")

            return OCRResult(text="", engine="unavailable", confidence=Decimal("0.00"), pages_processed=1, warnings=warnings)
        finally:
            try:
                prepared.unlink(missing_ok=True)
            except OSError:
                pass

    def _prepare_image(self, file_path: Path) -> Path:
        image = Image.open(file_path)
        image = image.convert("L")
        image = ImageOps.autocontrast(image)
        width, height = image.size
        if max(width, height) > 3000:
            image.thumbnail((3000, 3000), Image.Resampling.LANCZOS)
            width, height = image.size
        # Only double the size if the image is very small (max dimension < 1000px)
        if max(width, height) < 1000:
            image = image.resize((width * 2, height * 2), Image.Resampling.LANCZOS)
        # Avoid hard thresholding to preserve Tesseract's built-in Otsu thresholding performance

        tmp = tempfile.NamedTemporaryFile(prefix="sakina_ocr_img_", suffix=".png", delete=False)
        tmp_path = Path(tmp.name)
        tmp.close()
        image.save(tmp_path, format="PNG", optimize=True)
        return tmp_path

    def _ocr_prompt(self) -> str:
        return (
            "Tu es un moteur OCR financier. Extrais tout le texte visible du document, "
            "en conservant les lignes, montants, dates, numéros de facture, noms, taxes et tableaux. "
            "Ne commente pas. Retourne uniquement le texte brut."
        )

    def _ocr_with_gemini(self, image_path: Path) -> str:
        import time
        max_retries = 2
        try:
            mime = mimetypes.guess_type(str(image_path))[0] or "image/png"
            payload = {
                "contents": [
                    {
                        "parts": [
                            {"text": self._ocr_prompt()},
                            {
                                "inline_data": {
                                    "mime_type": mime,
                                    "data": base64.b64encode(image_path.read_bytes()).decode("ascii"),
                                }
                            },
                        ]
                    }
                ],
                "generationConfig": {"temperature": 0, "maxOutputTokens": 8192},
            }
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.gemini_model}:generateContent"
            
            for attempt in range(max_retries):
                response = requests.post(
                    url,
                    headers={"x-goog-api-key": self.gemini_api_key},
                    json=payload,
                    timeout=30,
                )
                if response.status_code == 429:
                    if attempt < max_retries - 1:
                        sleep_time = 2
                        logger.warning("Gemini API rate limited (429). Retrying in %s seconds...", sleep_time)
                        time.sleep(sleep_time)
                        continue
                    else:
                        raise ValueError("Le quota de l'API Gemini est dépassé (Erreur 429). Veuillez vérifier vos limites sur Google AI Studio ou réessayer plus tard.")
                
                response.raise_for_status()
                data = response.json()
                return self._extract_gemini_text(data).strip()
            return ""
        except Exception as exc:
            logger.warning("Gemini OCR failed: %s", exc)
            return ""

    def _extract_gemini_text(self, data: dict[str, Any]) -> str:
        parts = []
        for candidate in data.get("candidates", []):
            for part in candidate.get("content", {}).get("parts", []):
                if part.get("text"):
                    parts.append(part["text"])
        return "\n".join(parts)

    def _ocr_with_openai(self, image_path: Path) -> str:
        try:
            import openai

            mime = mimetypes.guess_type(str(image_path))[0] or "image/png"
            data_url = f"data:{mime};base64,{base64.b64encode(image_path.read_bytes()).decode('ascii')}"
            client = openai.OpenAI(api_key=self.openai_api_key)
            response = client.chat.completions.create(
                model=self.openai_model,
                temperature=0,
                messages=[
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": self._ocr_prompt()},
                            {"type": "image_url", "image_url": {"url": data_url}},
                        ],
                    }
                ],
                max_tokens=4096,
            )
            return (response.choices[0].message.content or "").strip()
        except Exception as exc:
            logger.warning("OpenAI OCR failed: %s", exc)
            return ""

    def _ocr_with_huggingface(self, image_path: Path) -> str:
        """OCR via HuggingFace Inference API (chat completions endpoint — vision models)."""
        try:
            mime = mimetypes.guess_type(str(image_path))[0] or "image/png"
            image_b64 = base64.b64encode(image_path.read_bytes()).decode("ascii")
            image_data_url = f"data:{mime};base64,{image_b64}"

            url = f"https://api-inference.huggingface.co/models/{self.hf_ocr_model}/v1/chat/completions"
            payload = {
                "model": self.hf_ocr_model,
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "image_url", "image_url": {"url": image_data_url}},
                            {"type": "text", "text": self._ocr_prompt()},
                        ],
                    }
                ],
                "max_tokens": 4096,
            }
            headers = {
                "Authorization": f"Bearer {self.hf_api_key}",
                "Content-Type": "application/json",
            }
            response = requests.post(url, headers=headers, json=payload, timeout=45)
            if response.status_code == 503:
                logger.warning("HuggingFace model loading (503) — skipping.")
                return ""
            response.raise_for_status()
            data = response.json()
            return (data.get("choices", [{}])[0].get("message", {}).get("content") or "").strip()
        except Exception as exc:
            logger.warning("HuggingFace OCR failed: %s", exc)
            return ""

    def _ocr_with_tesseract(self, image_path: Path) -> str:
        try:
            languages = getattr(settings, "OCR_TESSERACT_LANGUAGES", "fra+eng")
            result = subprocess.run(
                ["tesseract", str(image_path), "stdout", "-l", languages, "--psm", "3"],
                capture_output=True,
                text=True,
                check=False,
                timeout=getattr(settings, "OCR_TESSERACT_TIMEOUT", 45),
            )
            return result.stdout.strip()
        except Exception as exc:
            logger.warning("Tesseract OCR failed: %s", exc)
            return ""

    def extract_structured_data(self, raw_text: str, document_type: str, filename: str = "") -> dict[str, Any]:
        text = self._normalize_text(raw_text)
        local = self._local_extract(text, document_type, filename)
        ai = self._ai_structured_extract(text, document_type)
        if ai:
            local = self._deep_merge(local, ai)
            local.setdefault("extraction_method", "hybrid_ai")
        else:
            local.setdefault("extraction_method", "local_regex")
        local["quality"] = self._quality_report(local, text)
        return local

    def _normalize_text(self, text: str) -> str:
        text = text.replace("\u00a0", " ")
        text = re.sub(r"[ \t]+", " ", text)
        text = re.sub(r"\n{3,}", "\n\n", text)
        return text.strip()

    def _local_extract(self, text: str, document_type: str, filename: str) -> dict[str, Any]:
        amounts = self._extract_amounts(text)
        dates = self._extract_dates(text)
        currency = self._detect_currency(text)
        invoice_number = self._extract_invoice_number(text, filename)
        tax_amount = self._extract_tax(text)
        total = self._best_total(text, amounts)
        invoice_date = dates[0].isoformat() if dates else None
        due_date = self._extract_due_date(text, dates)
        partner = self._extract_partner_name(text)

        data: dict[str, Any] = {
            "document_type": document_type,
            "filename": filename,
            "language": "fr",
            "currency": currency,
            "amounts": [str(a) for a in amounts[:12]],
            "dates": [d.isoformat() for d in dates[:8]],
            "summary": {
                "partner_name": partner,
                "invoice_number": invoice_number,
                "invoice_date": invoice_date,
                "due_date": due_date,
                "subtotal": None,
                "tax_amount": str(tax_amount) if tax_amount is not None else None,
                "total": str(total) if total is not None else None,
            },
            "fields": {},
            "tables": [],
            "raw_preview": text[:1200],
        }

        if document_type == DocumentOCR.DocumentType.BANK_STATEMENT:
            data["bank_statement"] = self._extract_bank_statement_lines(text)
        elif document_type in {
            DocumentOCR.DocumentType.INVOICE,
            DocumentOCR.DocumentType.SUPPLIER_INVOICE,
            DocumentOCR.DocumentType.RECEIPT,
        }:
            data["invoice"] = self._extract_invoice_lines(text)
            data["line_items"] = data["invoice"]
        elif document_type in {
            DocumentOCR.DocumentType.PURCHASE_ORDER,
            DocumentOCR.DocumentType.DELIVERY_NOTE,
            DocumentOCR.DocumentType.RECEIPT_NOTE,
            DocumentOCR.DocumentType.STOCK_COUNT,
        }:
            data["inventory"] = self._extract_inventory_lines(text)
            data["line_items"] = data["inventory"]

        return data

    def _ai_structured_extract(self, text: str, document_type: str) -> dict[str, Any]:
        if not self.gemini_api_key or len(text) < 40:
            return {}
        try:
            prompt = f"""
Tu es un extracteur de donnees financieres OHADA. Retourne un JSON strict, sans markdown.
Type document: {document_type}
Texte OCR:
{text[:12000]}

Schema:
{{
  "summary": {{
    "partner_name": null,
    "invoice_number": null,
    "invoice_date": null,
    "due_date": null,
    "subtotal": null,
    "tax_amount": null,
    "total": null
  }},
  "fields": {{"tax_id": null, "address": null, "payment_terms": null}},
  "line_items": [{{"sku": null, "description": "", "quantity": null, "unit": null, "unit_price": null, "total": null}}],
  "risks": [],
  "recommended_accounting": {{"journal_type": null, "invoice_type": null}}
}}
"""
            payload = {"contents": [{"parts": [{"text": prompt}]}], "generationConfig": {"temperature": 0, "maxOutputTokens": 4096}}
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.gemini_model}:generateContent"
            response = requests.post(
                url,
                headers={"x-goog-api-key": self.gemini_api_key},
                json=payload,
                timeout=60,
            )
            response.raise_for_status()
            raw = self._extract_gemini_text(response.json())
            return self._parse_json_object(raw)
        except Exception as exc:
            logger.info("AI structured extraction unavailable: %s", exc)
            return {}

    def _parse_json_object(self, raw: str) -> dict[str, Any]:
        raw = raw.strip()
        raw = re.sub(r"^```(?:json)?|```$", "", raw, flags=re.IGNORECASE | re.MULTILINE).strip()
        match = re.search(r"\{.*\}", raw, re.DOTALL)
        if match:
            raw = match.group(0)
        try:
            value = json.loads(raw)
            return value if isinstance(value, dict) else {}
        except json.JSONDecodeError:
            return {}

    def _deep_merge(self, base: dict[str, Any], extra: dict[str, Any]) -> dict[str, Any]:
        for key, value in extra.items():
            if isinstance(value, dict) and isinstance(base.get(key), dict):
                base[key] = self._deep_merge(base[key], value)
            elif value not in (None, "", [], {}):
                base[key] = value
        return base

    def _extract_amounts(self, text: str) -> list[Decimal]:
        amounts = []
        for match in MONEY_RE.finditer(text):
            amount = self._to_decimal(match.group("amount"))
            if amount is not None and amount >= Decimal("0"):
                amounts.append(amount)
        return sorted(set(amounts), reverse=True)

    def _to_decimal(self, value: str | None) -> Decimal | None:
        if not value:
            return None
        cleaned = re.sub(r"[\s\u00a0\u202f]", "", value)
        comma_index = cleaned.rfind(",")
        dot_index = cleaned.rfind(".")
        if comma_index >= 0 and dot_index >= 0:
            decimal_separator = "," if comma_index > dot_index else "."
            thousands_separator = "." if decimal_separator == "," else ","
            cleaned = cleaned.replace(thousands_separator, "").replace(decimal_separator, ".")
        elif comma_index >= 0:
            decimal_digits = len(cleaned) - comma_index - 1
            cleaned = cleaned.replace(",", "." if decimal_digits in {1, 2} else "")
        elif dot_index >= 0:
            decimal_digits = len(cleaned) - dot_index - 1
            if decimal_digits not in {1, 2}:
                cleaned = cleaned.replace(".", "")
        try:
            return Decimal(cleaned).quantize(Decimal("0.01"))
        except (InvalidOperation, ValueError):
            return None

    def _extract_dates(self, text: str) -> list[date]:
        dates = []
        for pattern in DATE_PATTERNS:
            for match in pattern.finditer(text):
                y = int(match.group("y"))
                if y < 100:
                    y += 2000
                try:
                    dates.append(date(y, int(match.group("m")), int(match.group("d"))))
                except ValueError:
                    continue
        return sorted(set(dates))

    def _detect_currency(self, text: str) -> str:
        upper = text.upper()
        if "EUR" in upper or "€" in text:
            return "EUR"
        if "USD" in upper or "$" in text:
            return "USD"
        return "XOF"

    def _extract_invoice_number(self, text: str, filename: str) -> str | None:
        match = INVOICE_NUMBER_RE.search(text)
        if match:
            return match.group(1).strip(" .:-_")
        stem = Path(filename).stem
        fallback = re.search(r"([A-Z]{0,4}[-_]?\d{3,})", stem, re.IGNORECASE)
        return fallback.group(1) if fallback else None

    def _extract_tax(self, text: str) -> Decimal | None:
        match = TAX_RE.search(text)
        return self._to_decimal(match.group(1)) if match else None

    def _best_total(self, text: str, amounts: list[Decimal]) -> Decimal | None:
        total_patterns = [
            r"(?:net\s+a\s+payer|net\s+à\s+payer|total\s+ttc|montant\s+total|total)[^\d]{0,30}(\d{1,3}(?:[ .,\u00a0]\d{3})*(?:[,.]\d{1,2})?)",
            r"(?:amount\s+due|balance\s+due)[^\d]{0,30}(\d{1,3}(?:[ .,\u00a0]\d{3})*(?:[,.]\d{1,2})?)",
        ]
        for pattern in total_patterns:
            matches = re.findall(pattern, text, flags=re.IGNORECASE)
            if matches:
                amount = self._to_decimal(matches[-1])
                if amount:
                    return amount
        return amounts[0] if amounts else None

    def _extract_due_date(self, text: str, dates: list[date]) -> str | None:
        match = re.search(r"(?:echeance|échéance|due date|date limite)[^\d]{0,25}(\d{1,2}[/-]\d{1,2}[/-]\d{2,4})", text, re.IGNORECASE)
        if match:
            found = self._extract_dates(match.group(1))
            if found:
                return found[0].isoformat()
        if len(dates) >= 2:
            return dates[-1].isoformat()
        if dates:
            return (dates[0] + timedelta(days=30)).isoformat()
        return None

    def _extract_partner_name(self, text: str) -> str:
        lines = [line.strip(" -:\t") for line in text.splitlines() if line.strip()]
        stopwords = {"facture", "invoice", "recu", "reçu", "devis", "date", "total"}
        for line in lines[:10]:
            clean = re.sub(r"\s+", " ", line).strip()
            if len(clean) >= 3 and not any(s in clean.lower() for s in stopwords) and not re.fullmatch(r"[\d\s./:-]+", clean):
                return clean[:160]
        return ""

    def _extract_invoice_lines(self, text: str) -> list[dict[str, Any]]:
        items = []
        for line in text.splitlines():
            amounts = self._extract_amounts(line)
            if amounts and len(line) > 12 and not re.search(r"total|tva|taxe|subtotal|sous-total", line, re.IGNORECASE):
                items.append({"description": line.strip()[:220], "total": str(amounts[0])})
            if len(items) >= 20:
                break
        return items

    def _extract_bank_statement_lines(self, text: str) -> list[dict[str, Any]]:
        rows = []
        for line in text.splitlines():
            dates = self._extract_dates(line)
            amounts = self._extract_amounts(line)
            if dates and amounts:
                rows.append({"date": dates[0].isoformat(), "description": line.strip()[:260], "amount": str(amounts[0])})
            if len(rows) >= 80:
                break
        return rows

    def _extract_inventory_lines(self, text: str) -> list[dict[str, Any]]:
        rows = []
        for line in text.splitlines():
            clean = re.sub(r"\s+", " ", line).strip()
            if len(clean) < 8:
                continue
            amounts = self._extract_amounts(clean)
            qty_match = re.search(r"\b(?:qt[eé]|quantit[eé]|qty|qte|nombre)?\s*[:x]?\s*(\d+(?:[,.]\d{1,3})?)\s*(?:pcs|piece|pi[eè]ce|unit[eé]|kg|l|m|carton|boite|boîte)?\b", clean, re.IGNORECASE)
            sku_match = re.search(r"\b(?:sku|ref|réf|code|article)\s*[:#-]?\s*([A-Z0-9._/-]{2,})", clean, re.IGNORECASE)
            looks_like_item = qty_match or sku_match or len(amounts) >= 1
            if not looks_like_item:
                continue
            row = {
                "sku": sku_match.group(1) if sku_match else None,
                "description": clean[:240],
                "quantity": qty_match.group(1).replace(",", ".") if qty_match else None,
                "unit": self._extract_unit(clean),
                "unit_price": str(amounts[-1]) if len(amounts) >= 2 else None,
                "total": str(amounts[0]) if amounts else None,
            }
            rows.append(row)
            if len(rows) >= 80:
                break
        return rows

    def _extract_unit(self, text: str) -> str | None:
        match = re.search(r"\b(pcs|pieces|pi[eè]ces|unit[eé]s?|kg|l|m|cartons?|bo[iî]tes?)\b", text, re.IGNORECASE)
        return match.group(1) if match else None

    def _quality_report(self, data: dict[str, Any], text: str) -> dict[str, Any]:
        summary = data.get("summary", {})
        checks = {
            "has_text": len(text) >= 40,
            "has_amount": bool(summary.get("total") or data.get("amounts")),
            "has_date": bool(summary.get("invoice_date") or data.get("dates")),
            "has_partner": bool(summary.get("partner_name")),
            "has_reference": bool(summary.get("invoice_number")),
        }
        score = sum(1 for ok in checks.values() if ok) / len(checks) * 100
        return {
            "score": round(score, 1),
            "checks": checks,
            "needs_review": score < 70,
        }

    def suggest_accounting_mapping(self, document: DocumentOCR) -> dict[str, Any]:
        """Suggest company accounts for an invoice; callers must present them for confirmation."""
        accounts = list(
            Account.objects.filter(company=document.company, is_active=True)
            .order_by("code")
            .values("code", "name", "account_class", "account_type")[:200]
        )
        if not self.gemini_api_key:
            return {"suggestion": {}, "message": "Clé Gemini absente ; choisissez les comptes manuellement."}
        if not accounts:
            return {"suggestion": {}, "message": "Aucun compte actif disponible pour cette société."}

        data = document.extracted_data or {}
        prompt = (
            "Tu aides à préparer une écriture d'achat SYSCOHADA à partir d'une facture. "
            "Propose uniquement des comptes présents dans le catalogue fourni; n'invente jamais de code. "
            "Réponds uniquement en JSON strict avec expense_account_code, tax_account_code, "
            "supplier_account_code et reason. expense_account_code doit être une charge (classe 6), "
            "un stock (classe 3) ou une immobilisation (classe 2); tax_account_code un compte de TVA "
            "déductible de classe 4; supplier_account_code un fournisseur de classe 4 au passif. "
            "Si aucune correspondance n'est fiable, retourne null pour le code concerné.\n\n"
            f"Résumé OCR : {json.dumps(data.get('summary', {}), ensure_ascii=False)}\n"
            f"Lignes OCR : {json.dumps(data.get('line_items') or data.get('invoice') or [], ensure_ascii=False)[:6000]}\n"
            f"Texte OCR : {(document.raw_text or '')[:6000]}\n"
            f"Catalogue de comptes : {json.dumps(accounts, ensure_ascii=False)}\n"
            'Format: {"expense_account_code":null,"tax_account_code":null,'
            '"supplier_account_code":null,"reason":""}'
        )
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.gemini_model}:generateContent"
        try:
            response = requests.post(
                url,
                headers={"x-goog-api-key": self.gemini_api_key},
                json={
                    "contents": [{"parts": [{"text": prompt}]}],
                    "generationConfig": {"temperature": 0, "maxOutputTokens": 512},
                },
                timeout=30,
            )
            response.raise_for_status()
            suggestion = self._parse_json_object(self._extract_gemini_text(response.json()))
        except requests.RequestException as exc:
            logger.warning("Gemini accounting suggestion failed: %s", exc)
            return {"suggestion": {}, "message": "Suggestion IA indisponible ; choisissez les comptes manuellement."}
        except ValueError as exc:
            logger.warning("Gemini accounting suggestion returned invalid data: %s", exc)
            return {"suggestion": {}, "message": "Suggestion IA illisible ; choisissez les comptes manuellement."}

        account_by_code = {account["code"]: account for account in accounts}
        expense_code = suggestion.get("expense_account_code")
        tax_code = suggestion.get("tax_account_code")
        supplier_code = suggestion.get("supplier_account_code")
        expense = account_by_code.get(str(expense_code)) if expense_code else None
        tax = account_by_code.get(str(tax_code)) if tax_code else None
        supplier = account_by_code.get(str(supplier_code)) if supplier_code else None
        verified = {
            "expense_account_code": expense["code"] if expense and expense["account_class"] in {"2", "3", "6"} else None,
            "tax_account_code": tax["code"] if tax and tax["account_class"] == "4" else None,
            "supplier_account_code": supplier["code"] if supplier and supplier["account_class"] == "4" and supplier["account_type"] == Account.AccountType.LIABILITY else None,
            "reason": str(suggestion.get("reason") or "")[:500],
        }
        return {
            "suggestion": verified,
            "message": "" if any(verified[key] for key in ("expense_account_code", "supplier_account_code")) else "Aucune suggestion fiable ; choisissez les comptes manuellement.",
        }

    def create_invoice_from_ocr(
        self,
        document: DocumentOCR,
        invoice_data: dict[str, Any],
        accounting_data: dict[str, Any],
        user,
        invoice_type: str = Invoice.InvoiceType.SUPPLIER,
    ) -> tuple[Invoice, Transaction]:
        data = document.extracted_data or {}
        if document.linked_invoice_id:
            raise ValueError("Une facture est déjà liée à ce document OCR.")
        if invoice_type not in {Invoice.InvoiceType.CUSTOMER, Invoice.InvoiceType.SUPPLIER}:
            raise ValueError("Type de facture invalide.")

        required_fields = {
            "partner_name": "Partenaire",
            "invoice_number": "Numéro de facture",
            "invoice_date": "Date de facture",
            "due_date": "Date d'échéance",
            "subtotal": "Sous-total",
            "tax_amount": "Montant de taxe",
            "total": "Total",
            "currency": "Devise",
        }
        missing = [
            label for field, label in required_fields.items()
            if invoice_data.get(field) is None or not str(invoice_data.get(field, "")).strip()
        ]
        if missing:
            raise ValueError(f"Complétez les champs obligatoires : {', '.join(missing)}.")

        try:
            invoice_date = date.fromisoformat(str(invoice_data["invoice_date"]))
            due_date = date.fromisoformat(str(invoice_data["due_date"]))
        except ValueError as exc:
            raise ValueError("Les dates de facture et d'échéance doivent être valides.") from exc
        if due_date < invoice_date:
            raise ValueError("La date d'échéance ne peut pas précéder la date de facture.")

        def required_amount(field: str, label: str) -> Decimal:
            raw = str(invoice_data.get(field, "")).strip().replace(" ", "").replace(",", ".")
            try:
                amount = Decimal(raw).quantize(Decimal("0.01"))
            except (InvalidOperation, ValueError) as exc:
                raise ValueError(f"Le champ « {label} » doit contenir un montant valide.") from exc
            if not amount.is_finite() or amount < 0:
                raise ValueError(f"Le champ « {label} » doit être un montant positif ou nul.")
            return amount

        subtotal = required_amount("subtotal", "Sous-total")
        tax_amount = required_amount("tax_amount", "Montant de taxe")
        total = required_amount("total", "Total")
        if total <= 0:
            raise ValueError("Le total de la facture doit être supérieur à zéro.")
        if subtotal + tax_amount != total:
            raise ValueError("Le total doit être égal au sous-total plus les taxes.")

        company = document.company
        journal_type = Journal.JournalType.PURCHASES if invoice_type == Invoice.InvoiceType.SUPPLIER else Journal.JournalType.SALES
        try:
            journal_id = UUID(str(accounting_data.get("journal_id")))
        except (ValueError, TypeError, AttributeError) as exc:
            raise ValueError("Sélectionnez un journal actif du type correspondant à la facture.") from exc
        try:
            journal = Journal.objects.get(
                id=journal_id,
                company=company,
                journal_type=journal_type,
                is_active=True,
            )
        except (Journal.DoesNotExist, ValueError, TypeError) as exc:
            raise ValueError("Sélectionnez un journal actif du type correspondant à la facture.") from exc

        account_fields = ["main_account_id", "partner_account_id"]
        if tax_amount > 0:
            account_fields.append("tax_account_id")
        try:
            account_ids = {
                field: UUID(str(accounting_data.get(field)))
                for field in account_fields
            }
        except (ValueError, TypeError, AttributeError) as exc:
            raise ValueError("Sélectionnez les comptes de charge/produit, partenaire et taxe si applicable.") from exc
        accounts = {
            account.id: account
            for account in Account.objects.filter(company=company, is_active=True, id__in=account_ids.values())
        }
        selected_accounts = [accounts.get(account_id) for account_id in account_ids.values()]
        if any(account is None for account in selected_accounts):
            raise ValueError("Un compte sélectionné est invalide ou n'appartient pas à cette société.")
        main_account = accounts[account_ids["main_account_id"]]
        partner_account = accounts[account_ids["partner_account_id"]]
        tax_account = accounts.get(account_ids["tax_account_id"]) if tax_amount > 0 else None

        allowed_main_classes = {"2", "3", "6"} if invoice_type == Invoice.InvoiceType.SUPPLIER else {"7"}
        expected_partner_type = Account.AccountType.LIABILITY if invoice_type == Invoice.InvoiceType.SUPPLIER else Account.AccountType.ASSET
        expected_tax_type = Account.AccountType.ASSET if invoice_type == Invoice.InvoiceType.SUPPLIER else Account.AccountType.LIABILITY
        if main_account.account_class not in allowed_main_classes:
            raise ValueError("Le compte de charge/produit n'est pas cohérent avec le type de facture.")
        if partner_account.account_class != "4" or partner_account.account_type != expected_partner_type:
            raise ValueError("Le compte client/fournisseur doit être un compte de tiers de classe 4 approprié.")
        if tax_account and (tax_account.account_class != "4" or tax_account.account_type != expected_tax_type):
            raise ValueError("Le compte de taxe doit être un compte de tiers de classe 4 approprié.")

        invoice_number = str(invoice_data["invoice_number"]).strip()[:50]
        original_number = invoice_number
        suffix = 2
        while Invoice.objects.filter(company=company, invoice_number=invoice_number).exists():
            invoice_number = f"{original_number[:45]}-{suffix}"
            suffix += 1

        partner_name = str(invoice_data["partner_name"]).strip()[:255]
        currency = str(invoice_data["currency"]).strip().upper()
        if not partner_name:
            raise ValueError("Le nom du partenaire est obligatoire.")
        if len(currency) != 3:
            raise ValueError("La devise doit être un code de trois lettres, par exemple XOF.")

        line_items = data.get("line_items") or data.get("invoice") or []
        if not isinstance(line_items, list):
            line_items = []

        with transaction.atomic():
            entry_reference = f"OCR-{invoice_number}"[:50]
            entry = Transaction.objects.create(
                company=company,
                journal=journal,
                reference=entry_reference,
                date=invoice_date,
                description=f"Facture {invoice_number} — {partner_name}",
                total_debit=total,
                total_credit=total,
                currency=currency,
                status=Transaction.TransactionStatus.PENDING,
                created_by=user,
                source_document="ocr_document",
                source_id=str(document.id),
            )
            if invoice_type == Invoice.InvoiceType.SUPPLIER:
                if subtotal > 0:
                    TransactionLine.objects.create(
                        transaction=entry,
                        account=main_account,
                        debit=subtotal,
                        credit=Decimal("0.00"),
                        description=f"Charge facture {invoice_number}",
                        partner_name=partner_name,
                    )
                if tax_amount > 0:
                    TransactionLine.objects.create(
                        transaction=entry,
                        account=tax_account,
                        debit=tax_amount,
                        credit=Decimal("0.00"),
                        description=f"TVA déductible facture {invoice_number}",
                        partner_name=partner_name,
                    )
                TransactionLine.objects.create(
                    transaction=entry,
                    account=partner_account,
                    debit=Decimal("0.00"),
                    credit=total,
                    description=f"Fournisseur facture {invoice_number}",
                    partner_name=partner_name,
                )
            else:
                TransactionLine.objects.create(
                    transaction=entry,
                    account=partner_account,
                    debit=total,
                    credit=Decimal("0.00"),
                    description=f"Client facture {invoice_number}",
                    partner_name=partner_name,
                )
                if tax_amount > 0:
                    TransactionLine.objects.create(
                        transaction=entry,
                        account=tax_account,
                        debit=Decimal("0.00"),
                        credit=tax_amount,
                        description=f"TVA collectée facture {invoice_number}",
                        partner_name=partner_name,
                    )
                if subtotal > 0:
                    TransactionLine.objects.create(
                        transaction=entry,
                        account=main_account,
                        debit=Decimal("0.00"),
                        credit=subtotal,
                        description=f"Produit facture {invoice_number}",
                        partner_name=partner_name,
                    )

            invoice = Invoice.objects.create(
                company=company,
                invoice_number=invoice_number,
                invoice_type=invoice_type,
                partner_name=partner_name,
                invoice_date=invoice_date,
                due_date=due_date,
                subtotal=subtotal,
                tax_amount=tax_amount,
                total=total,
                amount_due=total,
                currency=currency,
                status=Invoice.InvoiceStatus.DRAFT,
                transaction=entry,
                notes=f"Créée depuis OCR : {document.filename}",
            )
            for item in line_items:
                if not isinstance(item, dict):
                    continue
                description = str(item.get("description") or item.get("label") or "").strip()
                if not description:
                    continue
                quantity = self._to_decimal(str(item.get("quantity") or "1")) or Decimal("1.00")
                unit_price = self._to_decimal(str(item.get("unit_price") or "0")) or Decimal("0.00")
                line_total = self._to_decimal(str(item.get("total") or "0")) or Decimal("0.00")
                InvoiceLine.objects.create(
                    invoice=invoice,
                    description=description[:255],
                    quantity=quantity,
                    unit_price=unit_price,
                    total=line_total,
                    revenue_account=main_account,
                )

            corrected_data = dict(data)
            corrected_summary = dict(corrected_data.get("summary") or {})
            corrected_summary.update({
                "partner_name": partner_name,
                "invoice_number": invoice_number,
                "invoice_date": invoice_date.isoformat(),
                "due_date": due_date.isoformat(),
                "subtotal": str(subtotal),
                "tax_amount": str(tax_amount),
                "total": str(total),
            })
            corrected_data["summary"] = corrected_summary
            corrected_data["currency"] = currency
            document.extracted_data = corrected_data
            document.linked_invoice = invoice
            document.status = DocumentOCR.Status.VALIDATED
            document.save(update_fields=["extracted_data", "linked_invoice", "status"])
        return invoice, entry

    def _date_or_today(self, value: str | None, default: date | None = None) -> date:
        if isinstance(value, date):
            return value
        if value:
            try:
                return datetime.fromisoformat(value).date()
            except ValueError:
                pass
        return default or timezone.now().date()
