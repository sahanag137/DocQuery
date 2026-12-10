# DocQuery – RAG-Based Documentation Question Answering System

## About the Project

DocQuery is a document-based question-answering system that helps users find information from their documents without having to read the entire file.

The main idea behind this project is to make document searching easier by allowing users to upload their documents and ask questions based on their content.

It uses **Retrieval-Augmented Generation (RAG)** to retrieve relevant information from uploaded documents and generate answers using an LLM. The answers are based on the available document content, along with relevant source references.

## Features

- **Document Upload:** Users can upload PDF, TXT and Markdown files.
- **Document Processing:** Uploaded documents are extracted, divided into smaller chunks and prepared for searching.
- **Semantic Search:** Uses sentence embeddings and FAISS to find relevant information from documents.
- **AI-Based Question Answering:** Uses a hosted LLM via Groq (configurable via `LLM_PROVIDER` and `LLM_MODEL`, with optional OpenRouter rollback) to generate grounded answers from retrieved document content.
- **Source References:** Displays the sources used to generate an answer.
- **Multiple Document Search:** Retrieves information across uploaded documents to answer questions.
- **Answer Validation:** Includes an abstention mechanism to avoid generating answers when relevant information is not available.
- **User Management:** Supports separate user access and authentication.
- **Admin Dashboard:** Provides an administrative interface to monitor users, documents and system activity.
- **Document Management:** Users can manage their uploaded documents.

## Technologies Used

### Frontend
- React
- Vite
- JavaScript
- CSS

### Backend
- Python
- FastAPI
- SQLAlchemy

### RAG and AI
- Retrieval-Augmented Generation (RAG)
- Sentence Transformers
- all-MiniLM-L6-v2
- FAISS
- Groq API (default, with optional OpenRouter rollback)
- LLM-based answer generation

### Database and Storage
- SQLite
- FAISS Vector Index
- Local Document Storage

## How It Works

DocQuery follows a Retrieval-Augmented Generation workflow.

1. **Document Upload:** The user uploads a document to the application.
2. **Text Extraction:** The backend extracts text from the uploaded document.
3. **Text Chunking:** The extracted text is divided into smaller chunks for better retrieval.
4. **Embedding Generation:** Sentence Transformers converts the text chunks into numerical embeddings.
5. **Vector Storage:** The embeddings are stored and indexed using FAISS.
6. **Question Processing:** When a user asks a question, the system converts it into an embedding.
7. **Relevant Chunk Retrieval:** FAISS searches for the most relevant chunks from the available documents.
8. **Answer Generation:** The retrieved context is passed to the configured LLM provider (Groq by default).
9. **Source Display:** The generated answer is presented along with its supporting source references.

## Project Structure

```text
DocQuery/
│
├── backend/
│   └── app/
│       ├── api/
│       ├── database/
│       ├── rag/
│       └── main.py
│
├── frontend/
│
├── data/
│   ├── documents/
│   ├── processed/
│   └── indexes/
│
├── requirements.txt
├── README.md
└── .gitignore
```

## Installation and Setup

### Prerequisites

Make sure you have the following installed:

- Python
- Node.js and npm
- Git

### 1. Clone the Repository

```bash
git clone https://github.com/sahanag137/DocQuery.git
```

Move into the project directory:

```bash
cd DocQuery
```

### 2. Backend Setup

Create a virtual environment:

```bash
python -m venv .venv
```

Activate the virtual environment on Windows:

```cmd
.venv\Scripts\activate
```

Install the required Python packages:

```bash
pip install -r requirements.txt
```

Configure the required environment variables in the backend configuration. Add your Groq API key (`GROQ_API_KEY`, or `OPENROUTER_API_KEY` if setting `LLM_PROVIDER=openrouter`) and the admin credentials using environment variables. Do not upload your `.env` file to GitHub.

Start the backend server:

```bash
cd backend
python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Backend URL:

```text
http://127.0.0.1:8000
```

API documentation:

```text
http://127.0.0.1:8000/docs
```

### 3. Frontend Setup

Open another terminal:

```bash
cd frontend
```

Install dependencies:

```bash
npm install
```

Start the frontend development server:

```bash
npm run dev
```

Frontend URL:

```text
http://localhost:5173
```

## Application Access

DocQuery provides separate access for users and administrators.

- **User:** Can access the document workspace and use the question-answering features.
- **Admin:** Can access the administrative dashboard to manage and monitor the application.

Admin credentials are configured on the backend and should not be exposed in the frontend or public repository.

## Future Improvements

Some improvements that can be added to DocQuery include:

- Improving PDF text extraction and page-level source highlighting.
- Improving retrieval accuracy and answer quality.
- Supporting more document formats.
- Adding more detailed RAG performance monitoring.
- Improving document search and filtering.
- Adding more analytics to the admin dashboard.

## Conclusion

DocQuery is an attempt to make information retrieval from documents easier and faster using RAG and Large Language Models.

Instead of manually searching through lengthy documents, users can upload their files and ask questions in a simple way. The system retrieves relevant information and generates answers with source references, making document-based question answering more convenient.

---

**Developed as a team project.**