from abc import ABC, abstractmethod
from typing import List
import os
import json
import urllib.request
from jarvis.events.exceptions import EventStorageException # or some other fail-closed exception

class EmbeddingProvider(ABC):
    @abstractmethod
    def get_embedding(self, text: str) -> List[float]:
        pass

class DeterministicEmbeddingProvider(EmbeddingProvider):
    """
    Proveedor de embeddings local, estricto y determinista.
    Genera vectores de 'Bag of Words' hasheados para permitir pruebas
    de similitud consistentes y aisladas (sin red ni modelos de ML).
    """
    def __init__(self, dimensions: int = 128):
        self.dimensions = dimensions

    def get_embedding(self, text: str) -> List[float]:
        import hashlib
        import math
        vec = [0.0] * self.dimensions
        if not text:
            return vec
            
        words = text.lower().split()
        for word in words:
            # Quitamos puntuacion basica
            word = word.strip(".,;:!?()[]{}")
            if not word:
                continue
            idx = int(hashlib.md5(word.encode()).hexdigest(), 16) % self.dimensions
            vec[idx] += 1.0
        
        # Normalize vector
        norm = math.sqrt(sum(v*v for v in vec))
        if norm > 0:
            vec = [v/norm for v in vec]
        return vec

class RealEmbeddingProvider(EmbeddingProvider):
    """
    Proveedor de embeddings usando la API de OpenAI (text-embedding-3-small).
    """
    def __init__(self, api_key: str = None, model: str = "text-embedding-3-small"):
        self.api_key = api_key if api_key is not None else os.environ.get("OPENAI_API_KEY", "")
        self.model = model

    def get_embedding(self, text: str) -> List[float]:
        if not self.api_key:
            # Fail closed on missing key
            raise RuntimeError("OPENAI_API_KEY missing for RealEmbeddingProvider")
            
        if not text:
            return []
            
        endpoint = "https://api.openai.com/v1/embeddings"
        payload = {
            "model": self.model,
            "input": text
        }
        
        try:
            data = json.dumps(payload).encode("utf-8")
            req = urllib.request.Request(
                endpoint,
                data=data,
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {self.api_key}"
                }
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                res_data = json.loads(resp.read().decode("utf-8"))
                return res_data["data"][0]["embedding"]
        except Exception as e:
            # Fail closed
            raise RuntimeError(f"Embedding API failed: {e}")