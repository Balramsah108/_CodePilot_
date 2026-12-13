from langchain_google_genai import ChatGoogleGenerativeAI, GoogleGenerativeAIEmbeddings

from .config import Settings


class Gemini:
    def __init__(self, settings: Settings):
        api_key = settings.gemini_api_key.get_secret_value()
        if not api_key:
            raise ValueError("Set GEMINI_API_KEY before starting a task.")
        self.chat = ChatGoogleGenerativeAI(model=settings.chat_model, api_key=api_key,
                                           temperature=0, timeout=45, max_retries=3,
                                           max_tokens=8192, api_version="v1", vertexai=False)
        self.embeddings = GoogleGenerativeAIEmbeddings(model=settings.embedding_model, api_key=api_key,
                                                       api_version="v1", vertexai=False,
                                                       client_args={"timeout": 45.0})
