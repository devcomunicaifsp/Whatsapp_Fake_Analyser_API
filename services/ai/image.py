import base64

from dataclasses import dataclass


# Imagem já decodificada, pronta para ser enviada ao Gemini (bytes) ou à Groq (data URL)
@dataclass(frozen=True)
class ImageInput:
    data: bytes
    mime_type: str

    # Nunca registrar no log: pode ter megabytes e é conteúdo do usuário
    def __repr__(self) -> str:
        return f"ImageInput(mime_type={self.mime_type!r}, size={len(self.data)})"

    @property
    def data_url(self) -> str:
        return f"data:{self.mime_type};base64,{base64.b64encode(self.data).decode('ascii')}"
