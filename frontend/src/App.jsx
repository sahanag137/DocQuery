
import { useCallback, useEffect, useRef, useState } from "react";
import "./App.css";
import Login from "./Login";
import Signup from "./Signup";
import ForgotPassword from "./ForgotPassword";
import ResetPassword from "./ResetPassword";
import SplashScreen from "./SplashScreen";
import AdminLogin from "./AdminLogin";
import AdminDashboard from "./AdminDashboard";

const API_URL =
  import.meta.env.VITE_API_BASE_URL ||
  import.meta.env.VITE_API_URL ||
  "http://127.0.0.1:8000";

const ALLOWED_EXTENSIONS = [".pdf", ".txt", ".md"];
const MAX_FILE_SIZE_BYTES = 25 * 1024 * 1024;

function getDocKey(doc) {
  return String(doc?.document_id || doc?.id || "");
}

function isSameDoc(a, b) {
  if (!a || !b) return false;
  const keyA = getDocKey(a);
  const keyB = getDocKey(b);
  if (keyA && keyB && keyA === keyB) return true;
  if (a.id != null && b.id != null && String(a.id) === String(b.id)) return true;
  if (
    a.document_id != null &&
    b.document_id != null &&
    String(a.document_id) === String(b.document_id)
  ) {
    return true;
  }
  return false;
}

function getDocName(doc) {
  return doc?.filename || doc?.original_filename || "Untitled document";
}

function getDocTypeLabel(doc) {
  const mimeOrType = (doc?.file_type || doc?.mime_type || "").toLowerCase();
  const name = getDocName(doc).toLowerCase();
  if (mimeOrType.includes("pdf") || name.endsWith(".pdf")) return "PDF";
  if (mimeOrType.includes("markdown") || name.endsWith(".md")) return "MD";
  if (mimeOrType.includes("plain") || mimeOrType.includes("text") || name.endsWith(".txt")) {
    return "TXT";
  }
  return "DOC";
}

function isDocUsable(doc) {
  const status = (doc?.processing_status || doc?.status || "").toLowerCase();
  return status === "processed" || status === "uploaded" || status === "indexed";
}

function formatFileSize(bytes) {
  if (!bytes || bytes < 1024) return `${bytes || 0} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(2)} MB`;
}

function deduplicateSources(sources) {
  if (!Array.isArray(sources)) return [];
  const seen = new Set();
  const unique = [];
  for (const src of sources) {
    if (!src) continue;
    const filename = src.filename || src.source || "Document source";
    const docId = src.document_id != null ? String(src.document_id) : null;
    const page = src.page_number ?? src.page ?? null;
    const chunkId = src.chunk_id ?? null;
    const chunkText = (src.chunk_text || src.text || "").trim();
    const highlightText = (src.highlight_text || "").trim() || null;
    const dedupeToken = chunkId != null ? `cid:${chunkId}` : `txt:${chunkText.slice(0, 60)}`;
    const key = `${docId || filename}::${page ?? "none"}::${dedupeToken}`;
    if (!seen.has(key)) {
      seen.add(key);
      unique.push({
        document_id: docId,
        filename,
        source: filename,
        page_number: page,
        page,
        chunk_id: chunkId,
        chunk_text: chunkText,
        highlight_text: highlightText,
        start_char: src.start_char ?? null,
        end_char: src.end_char ?? null,
        score: src.score ?? null,
      });
    }
  }
  return unique;
}

function groupSourcesByDocument(uniqueSources) {
  const groups = [];
  const byKey = new Map();
  uniqueSources.forEach((src, flatIndex) => {
    const groupKey = src.document_id || src.filename || src.source || "Document";
    if (!byKey.has(groupKey)) {
      const entry = {
        key: groupKey,
        document_id: src.document_id,
        filename: src.filename || src.source || "Document source",
        items: [],
      };
      byKey.set(groupKey, entry);
      groups.push(entry);
    }
    byKey.get(groupKey).items.push({ ...src, flatIndex });
  });
  return groups;
}


function App() {
  // SPA ROUTING
  const [currentPath, setCurrentPath] = useState(
    () => window.location.pathname || "/"
  );

  const navigateTo = useCallback((nextPath, { replace = false } = {}) => {
    const target = nextPath || "/";
    if (window.location.pathname !== target) {
      if (replace) {
        window.history.replaceState({}, "", target);
      } else {
        window.history.pushState({}, "", target);
      }
    }
    setCurrentPath(target);
  }, []);

  useEffect(() => {
    const handlePopState = () => {
      setCurrentPath(window.location.pathname || "/");
    };
    window.addEventListener("popstate", handlePopState);
    return () => window.removeEventListener("popstate", handlePopState);
  }, []);

  // AUTHENTICATION (USER + SEPARATE ADMIN)
  const [isLoggedIn, setIsLoggedIn] = useState(false);
  const [authPage, setAuthPage] = useState("login");
  const [currentUser, setCurrentUser] = useState(() => {
    try {
      const stored = localStorage.getItem("docquery_user");
      return stored ? JSON.parse(stored) : null;
    } catch {
      return null;
    }
  });
  const [isAdminLoggedIn, setIsAdminLoggedIn] = useState(false);
  const [adminUser, setAdminUser] = useState(() => {
    try {
      const stored = localStorage.getItem("docquery_admin_user");
      return stored ? JSON.parse(stored) : null;
    } catch {
      return null;
    }
  });
  const [checkingAuth, setCheckingAuth] = useState(true);
  const [resetToken, setResetToken] = useState("");
  const [feedbackByMessageId, setFeedbackByMessageId] = useState({});
  const [openIssuePickerMessageId, setOpenIssuePickerMessageId] = useState(null);

  // DOCUMENT AND CONVERSATION STATE
  const [documents, setDocuments] = useState([]);
  const [attachedDocuments, setAttachedDocuments] = useState([]);
  const [selectedLibraryDocIds, setSelectedLibraryDocIds] = useState([]);
  const [previewDocumentId, setPreviewDocumentId] = useState("");
  const [conversationId, setConversationId] = useState(null);

  // MULTI-FILE UPLOAD STATE
  const [selectedFiles, setSelectedFiles] = useState([]);
  const [uploadProgress, setUploadProgress] = useState(null);
  const [attachingDocs, setAttachingDocs] = useState(false);

  // CHAT STATE
  const [question, setQuestion] = useState("");
  const [messages, setMessages] = useState([]);

  // CHAT HISTORY STATE
  const [conversations, setConversations] = useState([]);
  const [loadingConversations, setLoadingConversations] = useState(false);
  const [chatSearch, setChatSearch] = useState("");
  const [renamingChatId, setRenamingChatId] = useState(null);
  const [renameValue, setRenameValue] = useState("");
  const [showChatMenu, setShowChatMenu] = useState(null);
  const [selectedConversationId, setSelectedConversationId] = useState(null);

  // LOADING AND UI STATE
  const [uploading, setUploading] = useState(false);
  const [asking, setAsking] = useState(false);
  const [loadingDocuments, setLoadingDocuments] = useState(false);
  const [error, setError] = useState("");
  const [sidebarOpen, setSidebarOpen] = useState(true);
  const [activeTab, setActiveTab] = useState("chat");
  const [zoom, setZoom] = useState(100);
  const [searchTerm, setSearchTerm] = useState("");

  // EVIDENCE VIEWER & SOURCE HIGHLIGHTING STATE
  const [viewerOpen, setViewerOpen] = useState(true);
  const [viewerPage, setViewerPage] = useState(1);
  const [viewerTotalPages, setViewerTotalPages] = useState(null);
  const [activeEvidence, setActiveEvidence] = useState(null);

  const fileInputRef = useRef(null);
  const messagesEndRef = useRef(null);
  const renameInputRef = useRef(null);
  const chatMenuRef = useRef(null);
  const isUploadingRef = useRef(false);
  const conversationIdRef = useRef(null);

  useEffect(() => {
    conversationIdRef.current = conversationId;
  }, [conversationId]);

  // AUTHENTICATION HEADERS
  function getAuthHeaders(extraHeaders = {}) {
    const token = localStorage.getItem("docquery_token");
    const headers = { ...extraHeaders };
    if (token) {
      headers.Authorization = `Bearer ${token}`;
    }
    return headers;
  }

  // DISPLAY ERROR MESSAGE FROM API
  function getApiErrorMessage(data, fallback) {
    const detail = data?.detail;
    if (Array.isArray(detail)) {
      return detail.map((item) => item.msg || JSON.stringify(item)).join(", ");
    }
    return typeof detail === "string" ? detail : fallback;
  }

  // CLOSE MENUS ON OUTSIDE CLICK
  useEffect(() => {
    function handleOutsideClick(e) {
      if (chatMenuRef.current && !chatMenuRef.current.contains(e.target)) {
        setShowChatMenu(null);
      }
    }
    document.addEventListener("mousedown", handleOutsideClick);
    return () => document.removeEventListener("mousedown", handleOutsideClick);
  }, []);

  // AUTO-FOCUS RENAME INPUT
  useEffect(() => {
    if (renamingChatId !== null) {
      renameInputRef.current?.focus();
    }
  }, [renamingChatId]);

  // CREATE OR REUSE CONVERSATION
  async function ensureConversation() {
    if (conversationIdRef.current) return conversationIdRef.current;

    const createResponse = await fetch(`${API_URL}/chats`, {
      method: "POST",
      headers: getAuthHeaders(),
      credentials: "include",
    });
    const createData = await createResponse.json();
    if (!createResponse.ok) {
      throw new Error(
        getApiErrorMessage(createData, "Unable to create a conversation.")
      );
    }
    const activeConversationId = createData.id;
    if (!activeConversationId) {
      throw new Error("Conversation ID was not returned by the server.");
    }
    conversationIdRef.current = activeConversationId;
    setConversationId(activeConversationId);
    setSelectedConversationId(activeConversationId);
    return activeConversationId;
  }

  // ATTACH ONE OR MORE DOCUMENTS TO THE CONVERSATION SEQUENTIALLY (NO DUPLICATES)
  async function attachDocumentsToConversation(docsToAttach, targetConversationId = null) {
    const validDocs = (docsToAttach || []).filter(Boolean);
    if (validDocs.length === 0) {
      return targetConversationId || conversationIdRef.current;
    }

    setAttachingDocs(true);
    try {
      const activeConversationId = targetConversationId || (await ensureConversation());

      let serverAttached = [];
      try {
        const listResp = await fetch(
          `${API_URL}/chats/${encodeURIComponent(activeConversationId)}/documents`,
          {
            headers: getAuthHeaders(),
            credentials: "include",
          }
        );
        if (listResp.ok) {
          const listData = await listResp.json();
          if (Array.isArray(listData)) serverAttached = listData;
        }
      } catch {
        serverAttached = attachedDocuments;
      }

      for (const doc of validDocs) {
        const docKey = getDocKey(doc);
        if (!docKey) continue;
        const alreadyAttached = serverAttached.some((existing) => isSameDoc(existing, doc));
        if (alreadyAttached) continue;

        const attachResponse = await fetch(
          `${API_URL}/chats/${encodeURIComponent(activeConversationId)}/documents`,
          {
            method: "POST",
            headers: getAuthHeaders({ "Content-Type": "application/json" }),
            credentials: "include",
            body: JSON.stringify({ document_id: docKey }),
          }
        );
        const attachData = await attachResponse.json().catch(() => ({}));
        if (!attachResponse.ok) {
          throw new Error(
            getApiErrorMessage(
              attachData,
              `Unable to attach '${getDocName(doc)}' to the conversation.`
            )
          );
        }
        serverAttached = [...serverAttached, doc];
      }

      // Sync authoritative attached document list from backend
      const refreshResp = await fetch(
        `${API_URL}/chats/${encodeURIComponent(activeConversationId)}/documents`,
        {
          headers: getAuthHeaders(),
          credentials: "include",
        }
      );
      if (refreshResp.ok) {
        const updatedList = await refreshResp.json();
        const normalized = Array.isArray(updatedList) ? updatedList : serverAttached;
        setAttachedDocuments(normalized);
        setPreviewDocumentId((prevId) => {
          if (prevId) return prevId;
          return normalized.length > 0 ? getDocKey(normalized[0]) : "";
        });
      } else {
        setAttachedDocuments(serverAttached);
        setPreviewDocumentId((prevId) => {
          if (prevId) return prevId;
          return serverAttached.length > 0 ? getDocKey(serverAttached[0]) : "";
        });
      }

      loadConversations(chatSearch);
      return activeConversationId;
    } finally {
      setAttachingDocs(false);
    }
  }

  // REMOVE A DOCUMENT ASSOCIATION FROM THE CURRENT CONVERSATION (KEEP LIBRARY FILE)
  async function removeDocumentFromConversation(doc) {
    const docKey = getDocKey(doc);
    if (!docKey) return;

    setError("");
    try {
      const activeCid = conversationIdRef.current;
      if (activeCid) {
        const resp = await fetch(
          `${API_URL}/chats/${encodeURIComponent(activeCid)}/documents/${encodeURIComponent(docKey)}`,
          {
            method: "DELETE",
            headers: getAuthHeaders(),
            credentials: "include",
          }
        );
        if (!resp.ok && resp.status !== 404) {
          const data = await resp.json().catch(() => ({}));
          throw new Error(
            getApiErrorMessage(data, "Unable to remove document from conversation.")
          );
        }
      }

      const remaining = attachedDocuments.filter((item) => !isSameDoc(item, doc));
      setAttachedDocuments(remaining);

      if (
        previewDocumentId &&
        isSameDoc({ document_id: previewDocumentId, id: previewDocumentId }, doc)
      ) {
        setPreviewDocumentId(remaining.length > 0 ? getDocKey(remaining[0]) : "");
      }
    } catch (err) {
      setError(err.message || "Unable to remove document from conversation.");
    }
  }

  // VERIFY USER AND ADMIN SESSIONS ON MOUNT
  useEffect(() => {
    async function verifySessions() {
      const userToken = localStorage.getItem("docquery_token");
      const adminToken = localStorage.getItem("docquery_admin_token");

      const checkUser = async () => {
        try {
          const headers = {};
          if (userToken) {
            headers.Authorization = `Bearer ${userToken}`;
          }
          const response = await fetch(`${API_URL}/auth/me`, {
            method: "GET",
            headers,
            credentials: "include",
          });
          if (response.ok) {
            const userData = await response.json();
            if (userData?.role !== "admin") {
              setCurrentUser(userData);
              setIsLoggedIn(true);
              localStorage.setItem("docquery_user", JSON.stringify(userData));
              return;
            }
          }
        } catch (err) {
          console.error("User session verification error:", err);
        }
        localStorage.removeItem("docquery_token");
        localStorage.removeItem("docquery_user");
        setIsLoggedIn(false);
        setCurrentUser(null);
      };

      const checkAdmin = async () => {
        try {
          const headers = {};
          if (adminToken) {
            headers.Authorization = `Bearer ${adminToken}`;
          }
          const response = await fetch(`${API_URL}/auth/admin/me`, {
            method: "GET",
            headers,
            credentials: "include",
          });
          if (response.ok) {
            const adminData = await response.json();
            if (adminData?.role === "admin") {
              setAdminUser(adminData);
              setIsAdminLoggedIn(true);
              localStorage.setItem("docquery_admin_user", JSON.stringify(adminData));
              return;
            }
          }
        } catch (err) {
          console.error("Admin session verification error:", err);
        }
        localStorage.removeItem("docquery_admin_token");
        localStorage.removeItem("docquery_admin_user");
        setIsAdminLoggedIn(false);
        setAdminUser(null);
      };

      await Promise.all([checkUser(), checkAdmin()]);
      setCheckingAuth(false);
    }
    verifySessions();
  }, []);

  // ROLE-BASED ROUTE PROTECTION
  useEffect(() => {
    if (checkingAuth) return;
    const cleanPath = (currentPath || "/").replace(/\/+$/, "") || "/";

    if (isAdminLoggedIn && cleanPath.startsWith("/admin")) {
      if (cleanPath === "/admin/login") {
        navigateTo("/admin", { replace: true });
      }
      return;
    }

    if (isAdminLoggedIn && !isLoggedIn) {
      navigateTo("/admin", { replace: true });
      return;
    }

    if (isLoggedIn) {
      if (
        cleanPath === "/" ||
        cleanPath === "/login" ||
        cleanPath === "/signup" ||
        cleanPath === "/forgot-password" ||
        cleanPath === "/reset-password" ||
        cleanPath.startsWith("/admin")
      ) {
        navigateTo("/workspace", { replace: true });
      }
      return;
    }

    if (cleanPath === "/workspace") {
      navigateTo("/login", { replace: true });
    } else if (cleanPath.startsWith("/admin") && cleanPath !== "/admin/login") {
      navigateTo("/admin/login", { replace: true });
    }
  }, [checkingAuth, currentPath, isAdminLoggedIn, isLoggedIn, navigateTo]);

  // LOAD DOCUMENTS AND CONVERSATIONS AFTER LOGIN
  useEffect(() => {
    if (isLoggedIn) {
      loadDocuments();
      loadConversations();
    }
  }, [isLoggedIn]);

  // AUTO SCROLL CHAT
  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  // LOAD CONVERSATIONS (chat history)
  const loadConversations = useCallback(
    async (search = chatSearch) => {
      setLoadingConversations(true);
      try {
        let url = `${API_URL}/chats?limit=100`;
        if (search && search.trim()) {
          url += `&search=${encodeURIComponent(search.trim())}`;
        }
        const response = await fetch(url, {
          headers: getAuthHeaders(),
          credentials: "include",
        });
        if (!response.ok) {
          throw new Error("Unable to load conversations.");
        }
        const data = await response.json();
        setConversations(Array.isArray(data) ? data : []);
      } catch (err) {
        console.error("Conversation loading error:", err);
      } finally {
        setLoadingConversations(false);
      }
    },
    [chatSearch]
  );

  // DEBOUNCED SEARCH
  useEffect(() => {
    if (!isLoggedIn) return;
    const timer = setTimeout(() => {
      loadConversations(chatSearch);
    }, 280);
    return () => clearTimeout(timer);
  }, [chatSearch, isLoggedIn]);

  // RESUME A PREVIOUS CONVERSATION (RESTORES ALL ATTACHED DOCUMENTS & CHAT HISTORY)
  async function resumeConversation(conv) {
    try {
      const response = await fetch(`${API_URL}/chats/${conv.id}`, {
        headers: getAuthHeaders(),
        credentials: "include",
      });
      if (!response.ok) {
        throw new Error("Unable to load conversation.");
      }
      const detail = await response.json();

      // Reconstruct messages into frontend Q&A format safely
      const rawMessages = detail.messages || [];
      const rebuilt = [];
      let idx = 0;
      while (idx < rawMessages.length) {
        const current = rawMessages[idx];
        if (current.role === "user") {
          const nextMsg = rawMessages[idx + 1];
          const hasAssistantReply = nextMsg && nextMsg.role === "assistant";
          const assistantMsg = hasAssistantReply ? nextMsg : null;
          let parsedSources = [];
          try {
            const meta = assistantMsg?.source_metadata;
            if (meta) {
              const arr = Array.isArray(meta) ? meta : JSON.parse(meta);
              parsedSources = deduplicateSources(arr);
            }
          } catch {
            parsedSources = [];
          }
          rebuilt.push({
            id: current.id,
            backendMessageId: assistantMsg ? assistantMsg.id : null,
            question: current.content,
            answer: assistantMsg ? assistantMsg.content : "",
            sources: parsedSources,
            loading: false,
          });
          idx += hasAssistantReply ? 2 : 1;
        } else {
          let parsedSources = [];
          try {
            const meta = current.source_metadata;
            if (meta) {
              const arr = Array.isArray(meta) ? meta : JSON.parse(meta);
              parsedSources = deduplicateSources(arr);
            }
          } catch {
            parsedSources = [];
          }
          rebuilt.push({
            id: current.id,
            backendMessageId: current.role === "assistant" ? current.id : null,
            question: "",
            answer: current.content,
            sources: parsedSources,
            loading: false,
          });
          idx += 1;
        }
      }

      // Restore ALL documents associated with this conversation
      const docs = Array.isArray(detail.documents) ? detail.documents : [];
      setAttachedDocuments(docs);
      setPreviewDocumentId(docs.length > 0 ? getDocKey(docs[0]) : "");
      setActiveEvidence(null);
      setViewerPage(1);
      setViewerTotalPages(null);
      setSelectedFiles([]);
      setUploadProgress(null);

      conversationIdRef.current = conv.id;
      setConversationId(conv.id);
      setSelectedConversationId(conv.id);
      setMessages(rebuilt);
      setQuestion("");
      setError("");
      setActiveTab("chat");

      try {
        const fbRes = await fetch(`${API_URL}/feedback/conversation/${conv.id}`, {
          headers: getAuthHeaders(),
          credentials: "include",
        });
        if (fbRes.ok) {
          const fbJson = await fbRes.json();
          setFeedbackByMessageId(fbJson.by_message_id || {});
        } else {
          setFeedbackByMessageId({});
        }
      } catch {
        setFeedbackByMessageId({});
      }
    } catch (err) {
      setError(err.message || "Unable to resume conversation.");
    }
  }

  // RENAME CONVERSATION
  async function renameConversation(id, newTitle) {
    const trimmed = newTitle.trim();
    if (!trimmed) {
      setRenamingChatId(null);
      return;
    }
    try {
      const response = await fetch(`${API_URL}/chats/${id}`, {
        method: "PATCH",
        headers: getAuthHeaders({ "Content-Type": "application/json" }),
        credentials: "include",
        body: JSON.stringify({ title: trimmed }),
      });
      if (!response.ok) {
        const data = await response.json();
        throw new Error(getApiErrorMessage(data, "Unable to rename conversation."));
      }
      setConversations((prev) =>
        prev.map((c) => (c.id === id ? { ...c, title: trimmed } : c))
      );
    } catch (err) {
      setError(err.message);
    } finally {
      setRenamingChatId(null);
      setRenameValue("");
    }
  }

  // DELETE CONVERSATION
  async function deleteConversation(id) {
    if (!window.confirm("Delete this conversation and all its messages?")) return;
    try {
      const response = await fetch(`${API_URL}/chats/${id}`, {
        method: "DELETE",
        headers: getAuthHeaders(),
        credentials: "include",
      });
      if (!response.ok) {
        const data = await response.json();
        throw new Error(getApiErrorMessage(data, "Unable to delete conversation."));
      }
      setConversations((prev) => prev.filter((c) => c.id !== id));
      if (selectedConversationId === id || conversationId === id) {
        conversationIdRef.current = null;
        setMessages([]);
        setConversationId(null);
        setSelectedConversationId(null);
        setAttachedDocuments([]);
        setPreviewDocumentId("");
        setActiveEvidence(null);
        setViewerPage(1);
        setViewerTotalPages(null);
        setSelectedFiles([]);
        setUploadProgress(null);
        setQuestion("");
      }
    } catch (err) {
      setError(err.message);
    } finally {
      setShowChatMenu(null);
    }
  }

  // SIGNUP
  function handleSignup() {
    // Signup.jsx handles its own API request.
  }

  // LOGIN
  function handleLogin(data) {
    if (data?.user) {
      setCurrentUser(data.user);
    } else {
      try {
        const stored = localStorage.getItem("docquery_user");
        if (stored) {
          setCurrentUser(JSON.parse(stored));
        }
      } catch {
        // Ignore invalid stored user data.
      }
    }
    setError("");
    setIsLoggedIn(true);
    navigateTo("/workspace", { replace: true });
  }

  // ADMIN LOGIN
  function handleAdminLogin(data) {
    if (data?.user) {
      setAdminUser(data.user);
    }
    setError("");
    setIsAdminLoggedIn(true);
    navigateTo("/admin", { replace: true });
  }

  // ADMIN LOGOUT
  async function handleAdminLogout() {
    try {
      const token = localStorage.getItem("docquery_admin_token");
      const headers = {};
      if (token) {
        headers.Authorization = `Bearer ${token}`;
      }
      await fetch(`${API_URL}/auth/admin/logout`, {
        method: "POST",
        headers,
        credentials: "include",
      });
    } catch (err) {
      console.warn("Admin logout error:", err);
    } finally {
      localStorage.removeItem("docquery_admin_token");
      localStorage.removeItem("docquery_admin_user");
      setIsAdminLoggedIn(false);
      setAdminUser(null);
      navigateTo("/", { replace: true });
    }
  }

  // LOAD DOCUMENTS
  async function loadDocuments() {
    setLoadingDocuments(true);
    try {
      const response = await fetch(`${API_URL}/documents`, {
        headers: getAuthHeaders(),
        credentials: "include",
      });
      if (!response.ok) {
        throw new Error("Unable to load documents.");
      }
      const data = await response.json();
      setDocuments(Array.isArray(data) ? data : data.documents || []);
    } catch (err) {
      console.error("Document loading error:", err);
    } finally {
      setLoadingDocuments(false);
    }
  }

  // VALIDATE ONE FILE INDEPENDENTLY
  function validateSingleFile(selected) {
    const lowerName = selected.name.toLowerCase();
    const hasValidExt = ALLOWED_EXTENSIONS.some((ext) => lowerName.endsWith(ext));
    const hasValidMime =
      selected.type === "application/pdf" ||
      selected.type === "text/plain" ||
      selected.type === "text/markdown";

    if (!hasValidExt && !hasValidMime) {
      return "Unsupported format (PDF, TXT, or MD only).";
    }
    if (selected.size > MAX_FILE_SIZE_BYTES) {
      return "Exceeds 25 MB size limit.";
    }
    return null;
  }

  // MULTI-FILE SELECTION
  function handleFileChange(event) {
    const picked = Array.from(event.target.files || []);
    if (picked.length === 0) return;

    const validationErrors = [];

    setSelectedFiles((prev) => {
      const activePrev = prev.filter(
        (item) => item.status === "pending" || item.status === "uploading"
      );
      const next = [...activePrev];

      for (const pickedFile of picked) {
        const duplicate = next.some(
          (item) =>
            item.name === pickedFile.name &&
            item.size === pickedFile.size &&
            item.file?.lastModified === pickedFile.lastModified
        );
        if (duplicate) continue;

        const validationError = validateSingleFile(pickedFile);
        if (validationError) {
          validationErrors.push(`${pickedFile.name}: ${validationError}`);
        }
        next.push({
          localId: `${pickedFile.name}-${pickedFile.size}-${pickedFile.lastModified}-${Math.random()
            .toString(36)
            .slice(2, 8)}`,
          file: pickedFile,
          name: pickedFile.name,
          size: pickedFile.size,
          status: validationError ? "error" : "pending",
          message: validationError || "Ready to upload",
          document: null,
        });
      }
      return next;
    });

    if (validationErrors.length > 0) {
      setError(validationErrors.join(" | "));
    } else {
      setError("");
    }

    event.target.value = "";
  }

  // REMOVE INDIVIDUAL FILE FROM UPLOAD QUEUE BEFORE UPLOADING
  function removeSelectedFile(localId) {
    setSelectedFiles((prev) => prev.filter((item) => item.localId !== localId));
  }

  function clearCompletedFiles() {
    setSelectedFiles((prev) =>
      prev.filter((item) => item.status === "pending" || item.status === "uploading")
    );
  }

  // UPLOAD SELECTED DOCUMENTS SEQUENTIALLY (PRESERVES SHARED FAISS INDEX INTEGRITY)
  async function uploadSelectedFiles({ attachToChat = activeTab === "chat" } = {}) {
    if (isUploadingRef.current) return;

    const pendingItems = selectedFiles.filter((item) => item.status === "pending");
    if (pendingItems.length === 0) {
      setError("Please select at least one valid document to upload.");
      return;
    }

    isUploadingRef.current = true;
    setUploading(true);
    setError("");

    const newlyProcessedDocs = [];
    const failedMessages = [];

    try {
      for (let i = 0; i < pendingItems.length; i++) {
        const item = pendingItems[i];
        setUploadProgress({
          current: i + 1,
          total: pendingItems.length,
          filename: item.name,
        });

        setSelectedFiles((prev) =>
          prev.map((entry) =>
            entry.localId === item.localId
              ? { ...entry, status: "uploading", message: "Uploading and indexing..." }
              : entry
          )
        );

        try {
          const formData = new FormData();
          formData.append("file", item.file);

          const response = await fetch(`${API_URL}/documents/upload`, {
            method: "POST",
            headers: getAuthHeaders(),
            credentials: "include",
            body: formData,
          });

          const data = await response.json().catch(() => ({}));
          if (!response.ok) {
            throw new Error(
              getApiErrorMessage(data, "Document upload failed. Please try again.")
            );
          }

          const uploadedId = data.document_id || data.id;
          if (!uploadedId) {
            throw new Error("Upload response did not contain a document ID.");
          }

          const procStatus = (data.processing_status || data.status || "").toLowerCase();
          if (procStatus === "failed") {
            const failMsg =
              data.message || "File uploaded, but document processing failed.";
            failedMessages.push(`${item.name}: ${failMsg}`);
            setSelectedFiles((prev) =>
              prev.map((entry) =>
                entry.localId === item.localId
                  ? { ...entry, status: "failed", message: failMsg, document: data }
                  : entry
              )
            );
            await loadDocuments();
            continue;
          }

          setSelectedFiles((prev) =>
            prev.map((entry) =>
              entry.localId === item.localId
                ? {
                    ...entry,
                    status: "processed",
                    message: data.message || "Processed and ready",
                    document: data,
                  }
                : entry
            )
          );

          newlyProcessedDocs.push(data);
          await loadDocuments();
        } catch (err) {
          const errMsg = err.message || "Unable to upload document.";
          failedMessages.push(`${item.name}: ${errMsg}`);
          setSelectedFiles((prev) =>
            prev.map((entry) =>
              entry.localId === item.localId
                ? { ...entry, status: "failed", message: errMsg }
                : entry
            )
          );
        }
      }

      if (attachToChat && newlyProcessedDocs.length > 0) {
        try {
          await attachDocumentsToConversation(newlyProcessedDocs);
          setPreviewDocumentId((prevId) => prevId || getDocKey(newlyProcessedDocs[0]));
        } catch (attachErr) {
          failedMessages.push(
            attachErr.message || "Unable to attach uploaded documents."
          );
        }
      } else if (!previewDocumentId && newlyProcessedDocs.length > 0) {
        setPreviewDocumentId(getDocKey(newlyProcessedDocs[0]));
      }

      if (failedMessages.length > 0) {
        setError(failedMessages.join(" | "));
      }
    } finally {
      setUploadProgress(null);
      setUploading(false);
      isUploadingRef.current = false;
    }
  }

  // ASK CROSS-DOCUMENT QUESTION
  async function handleAsk(event) {
    event.preventDefault();
    const trimmedQuestion = question.trim();

    const usableDocs = attachedDocuments.filter(isDocUsable);
    if (usableDocs.length === 0) {
      setError(
        "Upload or attach at least one successfully processed document before asking questions."
      );
      return;
    }

    if (!trimmedQuestion || asking) return;

    setError("");
    setQuestion("");

    const messageId = Date.now();
    setMessages((previous) => [
      ...previous,
      {
        id: messageId,
        question: trimmedQuestion,
        answer: "",
        sources: [],
        loading: true,
      },
    ]);
    setAsking(true);

    try {
      const activeConversationId = await attachDocumentsToConversation(usableDocs);

      const response = await fetch(
        `${API_URL}/query/${encodeURIComponent(activeConversationId)}`,
        {
          method: "POST",
          headers: getAuthHeaders({ "Content-Type": "application/json" }),
          credentials: "include",
          body: JSON.stringify({ question: trimmedQuestion, top_k: 10 }),
        }
      );

      const data = await response.json();
      if (!response.ok) {
        throw new Error(getApiErrorMessage(data, "Unable to get an answer."));
      }

      setMessages((previous) =>
        previous.map((message) =>
          message.id === messageId
            ? {
                ...message,
                backendMessageId: data.message_id || null,
                answer: data.answer,
                sources: deduplicateSources(data.sources || []),
                loading: false,
              }
            : message
        )
      );

      setSelectedConversationId(activeConversationId);
      loadConversations(chatSearch);
    } catch (err) {
      console.error("[DocQuery] Question error:", err);
      setMessages((previous) =>
        previous.map((message) =>
          message.id === messageId
            ? {
                ...message,
                answer: `Unable to get an answer: ${err.message}`,
                loading: false,
                failed: true,
              }
            : message
        )
      );
    } finally {
      setAsking(false);
    }
  }

  // SUMMARIZE THE CURRENTLY SELECTED DOCUMENT
  async function handleSummarize() {
    const usableDocs = attachedDocuments.filter(isDocUsable);
    if (usableDocs.length === 0 || asking) return;

    const targetDoc =
      usableDocs.find(
        (doc) =>
          previewDocumentId &&
          isSameDoc(doc, { document_id: previewDocumentId, id: previewDocumentId })
      ) || usableDocs[0];

    const targetDocId = getDocKey(targetDoc);
    const targetDocName = getDocName(targetDoc);

    setError("");
    setQuestion("");

    const messageId = Date.now();
    setMessages((previous) => [
      ...previous,
      {
        id: messageId,
        question: `Summarize '${targetDocName}'`,
        answer: "",
        sources: [],
        loading: true,
        isSummary: true,
      },
    ]);
    setAsking(true);

    try {
      const activeConversationId = await attachDocumentsToConversation(usableDocs);

      const response = await fetch(
        `${API_URL}/query/${encodeURIComponent(activeConversationId)}/summarize/${encodeURIComponent(targetDocId)}`,
        {
          method: "POST",
          headers: getAuthHeaders(),
          credentials: "include",
        }
      );

      const data = await response.json();
      if (!response.ok) {
        throw new Error(getApiErrorMessage(data, "Unable to summarize the document."));
      }

      setMessages((previous) =>
        previous.map((message) =>
          message.id === messageId
            ? {
                ...message,
                backendMessageId: data.message_id || null,
                answer: data.answer,
                sources: deduplicateSources(data.sources || []),
                loading: false,
              }
            : message
        )
      );

      setSelectedConversationId(activeConversationId);
      loadConversations(chatSearch);
    } catch (err) {
      console.error("[DocQuery] Summarization error:", err);
      setMessages((previous) =>
        previous.map((message) =>
          message.id === messageId
            ? {
                ...message,
                answer: `Unable to summarize the document: ${err.message}`,
                loading: false,
                failed: true,
              }
            : message
        )
      );
    } finally {
      setAsking(false);
    }
  }

  // HANDLE SUGGESTION BUTTONS
  function handleSuggestion(suggestion) {
    if (suggestion === "Summarize this document") {
      handleSummarize();
    } else {
      setQuestion(suggestion);
    }
  }

  // LIBRARY MULTI-SELECT HELPERS
  function toggleLibraryDocSelection(docKey) {
    setSelectedLibraryDocIds((prev) =>
      prev.includes(docKey)
        ? prev.filter((id) => id !== docKey)
        : [...prev, docKey]
    );
  }

  async function attachSelectedLibraryDocs() {
    const selectedDocs = documents.filter((doc) =>
      selectedLibraryDocIds.includes(getDocKey(doc))
    );
    if (selectedDocs.length === 0) return;

    setError("");
    try {
      await attachDocumentsToConversation(selectedDocs);
      setSelectedLibraryDocIds([]);
      setPreviewDocumentId((prevId) => prevId || getDocKey(selectedDocs[0]));
      setActiveTab("chat");
    } catch (err) {
      setError(err.message || "Unable to attach selected documents.");
    }
  }

  // SELECT A DOCUMENT FOR PLAIN PREVIEW
  async function selectPreviewDocument(docKey, initialPage = 1) {
    setPreviewDocumentId(docKey);
    setActiveEvidence(null);
    setViewerPage(initialPage);
    setViewerTotalPages(null);
    setViewerOpen(true);

    if (!docKey) return;
    try {
      const resp = await fetch(
        `${API_URL}/documents/${encodeURIComponent(docKey)}/highlight`,
        {
          method: "POST",
          headers: getAuthHeaders({ "Content-Type": "application/json" }),
          credentials: "include",
          body: JSON.stringify({ targets: [] }),
        }
      );
      if (resp.ok) {
        const meta = await resp.json();
        if (meta.total_pages) setViewerTotalPages(meta.total_pages);
      }
    } catch {
      // Non-fatal metadata fetch
    }
  }

  // RESOLVE DOCUMENT ID FOR A SOURCE CITATION (SUPPORTS BOTH NEW AND OLDER CHATS)
  function resolveSourceDocumentId(source) {
    if (source?.document_id) return String(source.document_id);
    const targetName = (source?.filename || source?.source || "").toLowerCase();
    if (!targetName) return "";
    const match =
      attachedDocuments.find((d) => getDocName(d).toLowerCase() === targetName) ||
      documents.find((d) => getDocName(d).toLowerCase() === targetName);
    return match ? getDocKey(match) : "";
  }

  // OPEN A CITED SOURCE IN THE EVIDENCE VIEWER WITH AUTOMATIC PYMUPDF HIGHLIGHTING
  async function openSourceEvidence(messageId, allSources, clickedIndex) {
    const normalized = deduplicateSources(allSources);
    const targetSource = normalized[clickedIndex];
    if (!targetSource) return;

    const targetPage = Math.max(1, Number(targetSource.page_number || targetSource.page || 1));
    const resolvedDocId = resolveSourceDocumentId(targetSource);

    setViewerOpen(true);
    setViewerPage(targetPage);

    if (!resolvedDocId) {
      setActiveEvidence({
        messageId,
        sources: normalized,
        activeIndex: clickedIndex,
        loadingHighlight: false,
        highlightError:
          "This source document is no longer available in your library.",
        documentId: "",
        filename: targetSource.filename || targetSource.source || "Document",
        isPdf: false,
        highlightId: null,
        highlightedPdfUrl: null,
        matchResult: null,
      });
      return;
    }

    setPreviewDocumentId(resolvedDocId);
    setActiveEvidence({
      messageId,
      sources: normalized,
      activeIndex: clickedIndex,
      loadingHighlight: true,
      highlightError: "",
      documentId: resolvedDocId,
      filename: targetSource.filename || targetSource.source || "Document",
      isPdf: true,
      highlightId: null,
      highlightedPdfUrl: null,
      matchResult: null,
    });

    // Collect relevant chunks for this PDF (if a broad summary sampled >4 sections,
    // restrict highlights to the clicked page so the whole document is not highlighted).
    const sameDocSources = normalized.filter((src) => {
      const srcDocId = resolveSourceDocumentId(src);
      return srcDocId && srcDocId === resolvedDocId;
    });

    const scopedSources =
      sameDocSources.length > 4
        ? sameDocSources.filter(
            (src) => Number(src.page_number || src.page || 1) === targetPage
          )
        : sameDocSources;

    const targets = scopedSources.map((src) => ({
      chunk_id: src.chunk_id,
      page_number: Math.max(1, Number(src.page_number || src.page || 1)),
      chunk_text: src.chunk_text || "",
      highlight_text: src.highlight_text || src.chunk_text || "",
      is_active:
        src.chunk_id === targetSource.chunk_id &&
        Number(src.page_number || src.page || 1) === targetPage,
    }));

    try {
      const response = await fetch(
        `${API_URL}/documents/${encodeURIComponent(resolvedDocId)}/highlight`,
        {
          method: "POST",
          headers: getAuthHeaders({ "Content-Type": "application/json" }),
          credentials: "include",
          body: JSON.stringify({ targets }),
        }
      );

      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        throw new Error(
          getApiErrorMessage(data, "Unable to open or highlight this source document.")
        );
      }

      if (data.total_pages) {
        setViewerTotalPages(data.total_pages);
      }

      const activeResult =
        (data.results || []).find(
          (r) =>
            String(r.chunk_id) === String(targetSource.chunk_id) &&
            Number(r.page_number) === targetPage
        ) ||
        (data.results || []).find((r) => Number(r.page_number) === targetPage) ||
        (data.results || [])[0] ||
        null;

      setActiveEvidence({
        messageId,
        sources: normalized,
        activeIndex: clickedIndex,
        loadingHighlight: false,
        highlightError: "",
        documentId: data.document_id || resolvedDocId,
        filename: data.filename || targetSource.filename || targetSource.source,
        isPdf: Boolean(data.is_pdf),
        highlightId: data.highlight_id || null,
        highlightedPdfUrl: data.highlighted_pdf_url || null,
        matchResult: activeResult,
      });
    } catch (err) {
      setActiveEvidence({
        messageId,
        sources: normalized,
        activeIndex: clickedIndex,
        loadingHighlight: false,
        highlightError:
          err.message || "Unable to open this PDF; showing retrieved evidence text.",
        documentId: resolvedDocId,
        filename: targetSource.filename || targetSource.source || "Document",
        isPdf: false,
        highlightId: null,
        highlightedPdfUrl: null,
        matchResult: null,
      });
    }
  }

  // OPEN A DOCUMENT IN THE VIEWER (AUTO-ATTACH IF CONVERSATION HAS NO DOCS YET)
  async function openDocumentInViewer(doc) {
    const docKey = getDocKey(doc);
    setError("");

    const alreadyInChat = attachedDocuments.some((d) => isSameDoc(d, doc));
    if (!alreadyInChat && attachedDocuments.length === 0 && !conversationIdRef.current) {
      setAttachedDocuments([doc]);
    }

    setActiveTab("chat");
    await selectPreviewDocument(docKey, 1);
  }

  // DELETE DOCUMENT PERMANENTLY FROM LIBRARY
  async function deleteDocument(id) {
    if (!window.confirm("Are you sure you want to permanently delete this document?")) {
      return;
    }
    try {
      const response = await fetch(`${API_URL}/documents/${encodeURIComponent(id)}`, {
        method: "DELETE",
        headers: getAuthHeaders(),
        credentials: "include",
      });
      if (!response.ok) {
        const data = await response.json();
        throw new Error(
          typeof data.detail === "string" ? data.detail : "Unable to delete document."
        );
      }

      const deletedStub = { document_id: String(id), id: String(id) };
      const remainingAttached = attachedDocuments.filter(
        (doc) => !isSameDoc(doc, deletedStub)
      );
      setAttachedDocuments(remainingAttached);
      setSelectedLibraryDocIds((prev) => prev.filter((key) => key !== String(id)));

      if (
        previewDocumentId &&
        isSameDoc({ document_id: previewDocumentId, id: previewDocumentId }, deletedStub)
      ) {
        setActiveEvidence(null);
        setViewerPage(1);
        setViewerTotalPages(null);
        setPreviewDocumentId(
          remainingAttached.length > 0 ? getDocKey(remainingAttached[0]) : ""
        );
      }

      await loadDocuments();
    } catch (err) {
      setError(err.message);
    }
  }

  // CREATE NEW CHAT
  function newChat() {
    conversationIdRef.current = null;
    setMessages([]);
    setQuestion("");
    setConversationId(null);
    setAttachedDocuments([]);
    setPreviewDocumentId("");
    setActiveEvidence(null);
    setViewerPage(1);
    setViewerTotalPages(null);
    setViewerOpen(true);
    setSelectedFiles([]);
    setUploadProgress(null);
    setSelectedConversationId(null);
    setError("");
    setActiveTab("chat");
  }

  // COPY ANSWER
  function copyAnswer(answer) {
    navigator.clipboard.writeText(answer).catch(() => {
      setError("Unable to copy answer.");
    });
  }

  // SUBMIT ANSWER FEEDBACK
  async function submitMessageFeedback(backendMessageId, rating, issueType = null) {
    if (!backendMessageId) return;
    try {
      const response = await fetch(`${API_URL}/feedback`, {
        method: "POST",
        headers: getAuthHeaders({ "Content-Type": "application/json" }),
        credentials: "include",
        body: JSON.stringify({
          conversation_id: conversationIdRef.current || conversationId || null,
          message_id: backendMessageId,
          rating,
          issue_type: issueType,
        }),
      });
      if (response.ok) {
        const saved = await response.json();
        setFeedbackByMessageId((prev) => ({
          ...prev,
          [String(backendMessageId)]: saved,
        }));
        if (rating === "helpful") {
          setOpenIssuePickerMessageId(null);
        } else if (issueType) {
          setOpenIssuePickerMessageId(null);
        } else {
          setOpenIssuePickerMessageId(backendMessageId);
        }
      }
    } catch (err) {
      console.warn("Unable to submit feedback:", err);
    }
  }

  // LOGOUT
  async function handleLogout() {
    try {
      await fetch(`${API_URL}/auth/logout`, {
        method: "POST",
        headers: getAuthHeaders(),
        credentials: "include",
      });
    } catch (err) {
      console.warn("Logout error:", err);
    } finally {
      localStorage.removeItem("docquery_token");
      localStorage.removeItem("docquery_user");

      conversationIdRef.current = null;
      setIsLoggedIn(false);
      setCurrentUser(null);
      setAuthPage("login");
      setAttachedDocuments([]);
      setSelectedLibraryDocIds([]);
      setPreviewDocumentId("");
      setActiveEvidence(null);
      setViewerPage(1);
      setViewerTotalPages(null);
      setViewerOpen(true);
      setSelectedFiles([]);
      setUploadProgress(null);
      setConversationId(null);
      setDocuments([]);
      setSearchTerm("");
      setMessages([]);
      setQuestion("");
      setError("");
      setActiveTab("chat");
      setConversations([]);
      setChatSearch("");
      setSelectedConversationId(null);
      setFeedbackByMessageId({});
      setOpenIssuePickerMessageId(null);
      navigateTo("/", { replace: true });
    }
  }

  // FILTER DOCUMENTS
  const filteredDocuments = documents.filter((document) => {
    const name = getDocName(document);
    return name.toLowerCase().includes(searchTerm.trim().toLowerCase());
  });

  const usableAttachedDocuments = attachedDocuments.filter(isDocUsable);
  const hasUsableDocument = usableAttachedDocuments.length > 0;

  const previewDocument =
    attachedDocuments.find(
      (doc) =>
        previewDocumentId &&
        isSameDoc(doc, { document_id: previewDocumentId, id: previewDocumentId })
    ) ||
    documents.find(
      (doc) =>
        previewDocumentId &&
        isSameDoc(doc, { document_id: previewDocumentId, id: previewDocumentId })
    ) ||
    null;

  const isPreviewDocAttached = previewDocument
    ? attachedDocuments.some((doc) => isSameDoc(doc, previewDocument))
    : false;

  const pendingUploadCount = selectedFiles.filter((f) => f.status === "pending").length;

  const authToken = localStorage.getItem("docquery_token");

  const useHighlightedPdf =
    Boolean(activeEvidence?.isPdf) &&
    Boolean(activeEvidence?.highlightedPdfUrl) &&
    String(activeEvidence.documentId) === String(previewDocumentId);

  const viewUrl = useHighlightedPdf
    ? `${API_URL}${activeEvidence.highlightedPdfUrl}&token=${encodeURIComponent(
        authToken || ""
      )}#page=${viewerPage}&zoom=${zoom}`
    : previewDocumentId
    ? `${API_URL}/documents/${encodeURIComponent(previewDocumentId)}/view?token=${encodeURIComponent(
        authToken || ""
      )}#page=${viewerPage}&zoom=${zoom}`
    : null;

  // RELATIVE TIME HELPER
  function timeAgo(dateString) {
    const diff = Date.now() - new Date(dateString).getTime();
    const mins = Math.floor(diff / 60000);
    if (mins < 1) return "just now";
    if (mins < 60) return `${mins}m ago`;
    const hours = Math.floor(mins / 60);
    if (hours < 24) return `${hours}h ago`;
    const days = Math.floor(hours / 24);
    if (days < 30) return `${days}d ago`;
    return new Date(dateString).toLocaleDateString();
  }

  function renderSelectedFilesList() {
    if (selectedFiles.length === 0) return null;
    return (
      <div className="selected-files-list">
        {selectedFiles.map((item) => {
          const lower = item.name.toLowerCase();
          const typeLabel = lower.endsWith(".pdf")
            ? "PDF"
            : lower.endsWith(".md")
            ? "MD"
            : lower.endsWith(".txt")
            ? "TXT"
            : "DOC";
          return (
            <div className={`selected-file status-${item.status}`} key={item.localId}>
              <span className="pdf-icon">{typeLabel}</span>
              <div>
                <strong>{item.name}</strong>
                <span>
                  {formatFileSize(item.size)} · {item.message}
                </span>
              </div>
              <span className={`file-queue-badge ${item.status}`}>{item.status}</span>
              <button
                className="text-button"
                disabled={uploading && item.status === "uploading"}
                onClick={() => removeSelectedFile(item.localId)}
              >
                Remove
              </button>
            </div>
          );
        })}
      </div>
    );
  }

  // AUTHENTICATION PAGES
  const cleanPath = (currentPath || "/").replace(/\/+$/, "") || "/";

  if (checkingAuth) {
    return (
      <div
        style={{
          minHeight: "100vh",
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          background: "#f3f5ef",
          fontFamily: "'DM Sans', sans-serif",
          color: "#24583d",
        }}
      >
        <p style={{ fontWeight: 600 }}>Loading workspace...</p>
      </div>
    );
  }

  if (isAdminLoggedIn && cleanPath.startsWith("/admin")) {
    return (
      <AdminDashboard
        currentPath={cleanPath}
        onNavigate={(path) => navigateTo(path)}
        adminUser={adminUser}
        onLogout={handleAdminLogout}
      />
    );
  }

  if (!isLoggedIn) {
    if (cleanPath === "/admin/login" || (cleanPath.startsWith("/admin") && !isAdminLoggedIn)) {
      return (
        <AdminLogin
          onAdminLogin={handleAdminLogin}
          onBackToSplash={() => navigateTo("/")}
        />
      );
    }

    if (cleanPath === "/signup" || authPage === "signup") {
      return (
        <Signup
          onSignup={handleSignup}
          onBackToLogin={() => {
            setAuthPage("login");
            navigateTo("/login");
          }}
          onBackToSplash={() => {
            setAuthPage("login");
            navigateTo("/");
          }}
        />
      );
    }

    if (cleanPath === "/forgot-password" || authPage === "forgot") {
      return (
        <ForgotPassword
          onBackToLogin={() => {
            setAuthPage("login");
            navigateTo("/login");
          }}
          onResetPassword={async (email) => {
            try {
              const response = await fetch(`${API_URL}/auth/forgot-password`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                credentials: "include",
                body: JSON.stringify({ email }),
              });
              const data = await response.json();
              if (!response.ok) {
                throw new Error(
                  getApiErrorMessage(data, "Unable to generate reset instructions.")
                );
              }
              if (!data.reset_token) {
                alert(
                  data.message ||
                    "If an account exists with this email, reset instructions have been generated."
                );
                return;
              }
              setResetToken(data.reset_token);
              setAuthPage("reset");
              navigateTo("/reset-password");
              alert("Reset token generated successfully. Enter your new password.");
            } catch (err) {
              alert(err.message || "Password reset request failed.");
            }
          }}
        />
      );
    }

    if (cleanPath === "/reset-password" || authPage === "reset") {
      return (
        <ResetPassword
          resetToken={resetToken}
          onBackToLogin={() => {
            setAuthPage("login");
            navigateTo("/login");
          }}
          onReset={async (passwordData) => {
            try {
              const response = await fetch(`${API_URL}/auth/reset-password`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                credentials: "include",
                body: JSON.stringify({
                  token: passwordData.token,
                  new_password: passwordData.password,
                }),
              });
              const data = await response.json();
              if (!response.ok) {
                throw new Error(
                  getApiErrorMessage(data, "Unable to reset your password.")
                );
              }
              alert(data.message || "Password reset successfully!");
              setResetToken("");
              setAuthPage("login");
              navigateTo("/login");
            } catch (err) {
              alert(err.message || "Password reset failed.");
            }
          }}
        />
      );
    }

    if (cleanPath === "/login") {
      return (
        <Login
          onLogin={handleLogin}
          onSignupClick={() => {
            setAuthPage("signup");
            navigateTo("/signup");
          }}
          onForgotPassword={() => {
            setAuthPage("forgot");
            navigateTo("/forgot-password");
          }}
          onBackToSplash={() => navigateTo("/")}
        />
      );
    }

    return (
      <SplashScreen
        onSelectUser={() => {
          setAuthPage("login");
          navigateTo("/login");
        }}
        onSelectAdmin={() => {
          navigateTo("/admin/login");
        }}
      />
    );
  }

  // MAIN DASHBOARD
  return (
    <div className="app-shell">
      {/* ------------------------------------------------------------------ */}
      {/* SIDEBAR                                                              */}
      {/* ------------------------------------------------------------------ */}
      <aside className={`sidebar ${sidebarOpen ? "" : "sidebar-closed"}`}>
        {/* Brand */}
        <div className="brand">
          <div className="brand-icon">D</div>
          {sidebarOpen && (
            <div>
              <h2>DocQuery</h2>
              <span>AI DOCUMENT ASSISTANT</span>
            </div>
          )}
        </div>

        {/* New conversation button */}
        <button className="new-chat-button" onClick={newChat}>
          <span>＋</span>
          {sidebarOpen && "New conversation"}
        </button>

        {/* Nav links */}
        <div className="sidebar-section">
          {sidebarOpen && <p className="sidebar-heading">WORKSPACE</p>}
          <button
            className={`sidebar-link ${activeTab === "chat" ? "active" : ""}`}
            onClick={() => setActiveTab("chat")}
          >
            <span>◫</span>
            {sidebarOpen && "AI Chat"}
          </button>
          <button
            className={`sidebar-link ${activeTab === "documents" ? "active" : ""}`}
            onClick={() => setActiveTab("documents")}
          >
            <span>▤</span>
            {sidebarOpen && "My Documents"}
          </button>
        </div>

        {/* Chat History — only when sidebar is open */}
        {sidebarOpen && (
          <div className="sidebar-section history-section">
            <p className="sidebar-heading">CHAT HISTORY</p>

            {/* Search bar */}
            <div className="history-search">
              <span className="history-search-icon">🔍</span>
              <input
                type="text"
                placeholder="Search conversations..."
                value={chatSearch}
                onChange={(e) => setChatSearch(e.target.value)}
              />
              {chatSearch && (
                <button
                  className="history-search-clear"
                  onClick={() => setChatSearch("")}
                  title="Clear search"
                >
                  ×
                </button>
              )}
            </div>


            {/* Conversation list */}
            <div className="conversation-list" ref={chatMenuRef}>
              {loadingConversations && (
                <p className="sidebar-muted history-loading">Loading...</p>
              )}

              {!loadingConversations && conversations.length === 0 && (
                <div className="history-empty">
                  <div className="history-empty-icon">💬</div>
                  <p>
                    {chatSearch
                      ? "No conversations match your search."
                      : "No conversations yet. Start a new chat!"}
                  </p>
                </div>
              )}

              {conversations.map((conv) => (
                <div
                  key={conv.id}
                  className={`conv-item ${
                    selectedConversationId === conv.id ? "selected" : ""
                  }`}
                >
                  {/* Rename mode */}
                  {renamingChatId === conv.id ? (
                    <input
                      ref={renameInputRef}
                      className="conv-rename-input"
                      value={renameValue}
                      onChange={(e) => setRenameValue(e.target.value)}
                      onBlur={() => renameConversation(conv.id, renameValue)}
                      onKeyDown={(e) => {
                        if (e.key === "Enter") renameConversation(conv.id, renameValue);
                        if (e.key === "Escape") {
                          setRenamingChatId(null);
                          setRenameValue("");
                        }
                      }}
                      maxLength={255}
                    />
                  ) : (
                    <>
                      {/* Main clickable area — resume conversation */}
                      <button
                        className="conv-main"
                        onClick={() => resumeConversation(conv)}
                        title={conv.title}
                      >
                        <span className="conv-title">{conv.title}</span>
                        <span className="conv-meta">
                          <span className="conv-time">{timeAgo(conv.updated_at)}</span>
                        </span>
                      </button>

                      {/* 3-dot menu trigger */}
                      <button
                        className="conv-menu-trigger"
                        title="Options"
                        onClick={(e) => {
                          e.stopPropagation();
                          setShowChatMenu(showChatMenu === conv.id ? null : conv.id);
                        }}
                      >
                        ⋮
                      </button>

                      {/* Dropdown menu */}
                      {showChatMenu === conv.id && (
                        <div className="conv-menu">
                          <button
                            onClick={() => {
                              setRenamingChatId(conv.id);
                              setRenameValue(conv.title);
                              setShowChatMenu(null);
                            }}
                          >
                            ✏️ Rename
                          </button>

                          <button
                            className="conv-menu-delete"
                            onClick={() => {
                              setShowChatMenu(null);
                              deleteConversation(conv.id);
                            }}
                          >
                            🗑️ Delete
                          </button>
                        </div>
                      )}
                    </>
                  )}
                </div>
              ))}
            </div>
          </div>
        )}

        {/* User profile + logout */}
        <div className="sidebar-bottom">
          <div className="profile-avatar">
            {(currentUser?.full_name || "U").charAt(0).toUpperCase()}
          </div>
          {sidebarOpen && (
            <div className="profile-info">
              <strong>{currentUser?.full_name || "My Workspace"}</strong>
              <span>{currentUser?.email || "Personal account"}</span>
            </div>
          )}
          <button className="icon-button" onClick={handleLogout} title="Logout">
            ↪
          </button>
        </div>
      </aside>

      {/* ------------------------------------------------------------------ */}
      {/* MAIN CONTENT AREA                                                    */}
      {/* ------------------------------------------------------------------ */}
      <main className="main-area">
        <header className="topbar">
          <div className="topbar-left">
            <button
              className="icon-button"
              onClick={() => setSidebarOpen(!sidebarOpen)}
              title="Toggle sidebar"
            >
              ☰
            </button>
            <span className="breadcrumb">Workspace /</span>
            <strong>
              {activeTab === "documents" ? "Documents" : "AI Assistant"}
            </strong>
          </div>

          <div className="topbar-right">
            <span className="status-indicator" />
            <span>Document workspace</span>
          </div>
        </header>

        {error && (
          <div className="error-banner">
            <span>{error}</span>
            <button onClick={() => setError("")}>×</button>
          </div>
        )}

        {/* Hidden multi-file input */}
        <input
          ref={fileInputRef}
          type="file"
          multiple
          accept=".pdf,.txt,.md,application/pdf,text/plain,text/markdown"
          hidden
          onChange={handleFileChange}
        />

        <div className="main-content">
          {/* ---------------------------------------------------------------- */}
          {/* DOCUMENTS TAB                                                      */}
          {/* ---------------------------------------------------------------- */}
        {activeTab === "documents" ? (
          <section className="documents-page">
            <div className="page-heading">
              <div>
                <span className="eyebrow">YOUR LIBRARY</span>
                <h1>My Documents</h1>
                <p>
                  Upload documents, select one or multiple files, and attach them to your
                  active conversation.
                </p>
              </div>
              <button
                className="primary-button"
                disabled={uploading}
                onClick={() => fileInputRef.current?.click()}
              >
                {uploadProgress
                  ? `Uploading ${uploadProgress.current}/${uploadProgress.total}...`
                  : "＋ Upload Documents"}
              </button>
            </div>

            {selectedFiles.length > 0 && (
              <div className="upload-queue-card">
                <div className="upload-queue-header">
                  <div>
                    <strong>Selected files ({selectedFiles.length})</strong>
                    {uploadProgress && (
                      <span className="upload-progress-text">
                        Uploading document {uploadProgress.current} of {uploadProgress.total}:{" "}
                        {uploadProgress.filename}...
                      </span>
                    )}
                  </div>
                  <div className="upload-queue-actions">
                    {!uploading && pendingUploadCount > 0 && (
                      <button
                        className="primary-button"
                        onClick={() => uploadSelectedFiles({ attachToChat: false })}
                      >
                        Upload ({pendingUploadCount})
                      </button>
                    )}
                    {!uploading && (
                      <button className="text-button" onClick={() => setSelectedFiles([])}>
                        Clear
                      </button>
                    )}
                  </div>
                </div>

                {renderSelectedFilesList()}
              </div>
            )}

            <div className="library-toolbar">
              <div className="document-search">
                <input
                  type="text"
                  placeholder="Search documents by filename..."
                  value={searchTerm}
                  onChange={(event) => setSearchTerm(event.target.value)}
                />
              </div>

              <div className="library-selection-actions">
                {attachedDocuments.length > 0 && (
                  <button
                    className="secondary-button"
                    onClick={() => setActiveTab("chat")}
                  >
                    Active chat: {attachedDocuments.length} attached ↗
                  </button>
                )}

                {selectedLibraryDocIds.length > 0 && (
                  <>
                    <button
                      className="primary-button"
                      disabled={attachingDocs}
                      onClick={attachSelectedLibraryDocs}
                    >
                      {attachingDocs
                        ? "Attaching..."
                        : `Attach selected (${selectedLibraryDocIds.length}) to chat`}
                    </button>
                    <button
                      className="text-button"
                      onClick={() => setSelectedLibraryDocIds([])}
                    >
                      Clear selection
                    </button>
                  </>
                )}
              </div>
            </div>

            <div className="document-grid">
              {filteredDocuments.map((document) => {
                const id = getDocKey(document);
                const docName = getDocName(document);
                const typeLabel = getDocTypeLabel(document);
                const docDate = document.upload_date || document.uploaded_at;
                const docStatus = (
                  document.processing_status ||
                  document.status ||
                  "uploaded"
                ).toLowerCase();
                const usable = isDocUsable(document);
                const isAttached = attachedDocuments.some((d) => isSameDoc(d, document));
                const isSelected = selectedLibraryDocIds.includes(id);

                return (
                  <div
                    className={`document-card ${isAttached ? "is-attached" : ""} ${
                      isSelected ? "is-selected" : ""
                    }`}
                    key={id}
                  >
                    <div className="document-card-top">
                      <div className="document-card-left">
                        <input
                          type="checkbox"
                          className="doc-select-checkbox"
                          checked={isSelected}
                          disabled={!usable}
                          title={
                            usable
                              ? "Select document to attach to conversation"
                              : "Failed or incomplete documents cannot be attached"
                          }
                          onChange={() => toggleLibraryDocSelection(id)}
                        />
                        <div className="pdf-icon">{typeLabel}</div>
                      </div>
                      <div className="document-badges">
                        {isAttached && (
                          <span className="attached-pill">In chat</span>
                        )}
                        <span
                          className={`document-status ${
                            usable ? "ready" : docStatus === "failed" ? "failed" : ""
                          }`}
                        >
                          {docStatus}
                        </span>
                      </div>
                    </div>

                    <h3>{docName}</h3>

                    <p>
                      {docDate
                        ? new Date(docDate).toLocaleDateString()
                        : "Date unavailable"}
                      {document.file_size ? ` · ${formatFileSize(document.file_size)}` : ""}
                    </p>

                    <div className="document-card-actions">
                      {isAttached ? (
                        <button
                          className="detach-button"
                          onClick={() => removeDocumentFromConversation(document)}
                          title="Remove from active conversation (keeps file in library)"
                        >
                          Remove from chat
                        </button>
                      ) : (
                        <button
                          disabled={!usable || attachingDocs}
                          onClick={() => attachDocumentsToConversation([document])}
                          title={
                            usable
                              ? "Attach to current conversation"
                              : "Document processing did not succeed"
                          }
                        >
                          Attach to chat
                        </button>
                      )}
                      <button onClick={() => openDocumentInViewer(document)}>
                        Open
                      </button>
                      <button
                        className="delete-button"
                        onClick={() => deleteDocument(id)}
                      >
                        Delete
                      </button>
                    </div>
                  </div>
                );
              })}

              {filteredDocuments.length === 0 && (
                <div className="empty-documents">
                  <div>▤</div>
                  <h3>
                    {documents.length === 0
                      ? "Your library is empty"
                      : "No matching documents found"}
                  </h3>
                  <p>
                    {documents.length === 0
                      ? "Upload your first PDF, TXT, or Markdown file to get started."
                      : "Try searching with a different filename."}
                  </p>
                </div>
              )}
            </div>
          </section>
        ) : (
          /* ---------------------------------------------------------------- */
          /* CHAT TAB                                                           */
          /* ---------------------------------------------------------------- */
          <section className="workspace">
            <div className="workspace-heading">
              <div>
                <span className="eyebrow">YOUR AI READING SPACE</span>
                <h1>Chat with your documents.</h1>
                <p>
                  Upload one or multiple documents, attach them to this conversation, and
                  ask questions across all attached files with verified references.
                </p>
              </div>
            </div>

            {attachedDocuments.length === 0 && (
              <div className="upload-panel">
                <div className="upload-symbol">↑</div>
                <h2>Start with your documents</h2>
                <p>
                  Upload one or more PDF, TXT, or Markdown files to ask cross-document
                  questions.
                </p>

                <div className="upload-panel-buttons">
                  <button
                    className="primary-button"
                    disabled={uploading}
                    onClick={() => fileInputRef.current?.click()}
                  >
                    {uploadProgress
                      ? `Uploading document ${uploadProgress.current} of ${uploadProgress.total}...`
                      : selectedFiles.length > 0
                      ? "＋ Add more files"
                      : "Choose files"}
                  </button>
                  {documents.length > 0 && (
                    <button
                      className="secondary-button"
                      disabled={uploading}
                      onClick={() => setActiveTab("documents")}
                    >
                      Select from library
                    </button>
                  )}
                </div>

                {uploadProgress && (
                  <p className="upload-progress-text">
                    Uploading document {uploadProgress.current} of {uploadProgress.total}:{" "}
                    {uploadProgress.filename}...
                  </p>
                )}

                {renderSelectedFilesList()}

                {selectedFiles.length > 0 && (
                  <div className="upload-submit-row">
                    {pendingUploadCount > 0 && (
                      <button
                        className="primary-button upload-submit"
                        disabled={uploading}
                        onClick={() => uploadSelectedFiles({ attachToChat: true })}
                      >
                        {uploading
                          ? `Uploading (${uploadProgress?.current || 1}/${uploadProgress?.total || pendingUploadCount})...`
                          : `Upload and process (${pendingUploadCount})`}
                      </button>
                    )}
                    {!uploading && selectedFiles.some((f) => f.status !== "pending") && (
                      <button
                        className="text-button"
                        onClick={clearCompletedFiles}
                      >
                        Clear finished
                      </button>
                    )}
                  </div>
                )}

                <span className="upload-note">
                  PDF, TXT, or Markdown · Maximum size 25 MB per file
                </span>
              </div>
            )}

            {attachedDocuments.length > 0 && (selectedFiles.length > 0 || uploading) && (
              <div className="upload-queue-card">
                <div className="upload-queue-header">
                  <div>
                    <strong>Adding documents ({selectedFiles.length})</strong>
                    {uploadProgress && (
                      <span className="upload-progress-text">
                        Uploading document {uploadProgress.current} of {uploadProgress.total}:{" "}
                        {uploadProgress.filename}...
                      </span>
                    )}
                  </div>
                  <div className="upload-queue-actions">
                    {!uploading && pendingUploadCount > 0 && (
                      <button
                        className="primary-button"
                        onClick={() => uploadSelectedFiles({ attachToChat: true })}
                      >
                        Upload & attach ({pendingUploadCount})
                      </button>
                    )}
                    {!uploading && (
                      <button className="text-button" onClick={() => setSelectedFiles([])}>
                        Dismiss
                      </button>
                    )}
                  </div>
                </div>

                {renderSelectedFilesList()}
              </div>
            )}

            {attachedDocuments.length > 0 && (
              <div className="attached-documents-bar">
                <div className="attached-documents-header">
                  <div>
                    <strong>
                      Documents in this conversation ({attachedDocuments.length})
                    </strong>
                    <span>
                      Click a document to preview it or remove individual files from this
                      chat.
                    </span>
                  </div>
                  <div className="attached-documents-actions">
                    <button
                      className="secondary-button"
                      disabled={uploading}
                      onClick={() => fileInputRef.current?.click()}
                    >
                      ＋ Upload files
                    </button>
                    <button
                      className="secondary-button"
                      onClick={() => setActiveTab("documents")}
                    >
                      ＋ Add from library
                    </button>
                  </div>
                </div>

                <div className="attached-docs-list">
                  {attachedDocuments.map((doc) => {
                    const docKey = getDocKey(doc);
                    const docName = getDocName(doc);
                    const docType = getDocTypeLabel(doc);
                    const docStatus = (
                      doc.processing_status ||
                      doc.status ||
                      "uploaded"
                    ).toLowerCase();
                    const usable = isDocUsable(doc);
                    const isViewing =
                      previewDocument && isSameDoc(doc, previewDocument);

                    return (
                      <div
                        className={`attached-doc-chip ${isViewing ? "viewing" : ""} ${
                          !usable ? "unusable" : ""
                        }`}
                        key={docKey}
                      >
                        <button
                          type="button"
                          className="attached-doc-select"
                          onClick={() => selectPreviewDocument(docKey)}
                          title={`Preview ${docName}`}
                        >
                          <span className="attached-doc-type">{docType}</span>
                          <span className="attached-doc-name">{docName}</span>
                          <span
                            className={`attached-doc-status ${
                              usable ? "ready" : docStatus === "failed" ? "failed" : ""
                            }`}
                          >
                            {docStatus}
                          </span>
                          {isViewing && <span className="viewing-tag">Viewing</span>}
                        </button>
                        <button
                          type="button"
                          className="attached-doc-remove"
                          title={`Remove ${docName} from this conversation`}
                          onClick={() => removeDocumentFromConversation(doc)}
                        >
                          ×
                        </button>
                      </div>
                    );
                  })}
                </div>
              </div>
            )}

            <div className={`work-panels ${viewerOpen ? "" : "viewer-closed"}`}>
              {/* Document viewer */}
              {viewerOpen && (
                <section className="viewer-panel">
                  <div className="panel-heading">
                    <div className="viewer-heading-title">
                      <span className="panel-icon">▤</span>
                      <strong>
                        {previewDocument ? getDocName(previewDocument) : "Document viewer"}
                      </strong>
                    </div>
                    <div className="viewer-tools">
                      {attachedDocuments.length > 1 && (
                        <select
                          className="viewer-doc-select"
                          value={previewDocument ? getDocKey(previewDocument) : ""}
                          onChange={(e) => selectPreviewDocument(e.target.value)}
                          title="Switch previewed document"
                        >
                          {attachedDocuments.map((doc) => (
                            <option key={getDocKey(doc)} value={getDocKey(doc)}>
                              {getDocName(doc)}
                            </option>
                          ))}
                        </select>
                      )}

                      {previewDocumentId && (
                        <div className="viewer-page-nav">
                          <button
                            type="button"
                            disabled={viewerPage <= 1}
                            onClick={() => setViewerPage((p) => Math.max(1, p - 1))}
                            title="Previous page"
                          >
                            ‹
                          </button>
                          <span>
                            Page {viewerPage}
                            {viewerTotalPages ? ` / ${viewerTotalPages}` : ""}
                          </span>
                          <button
                            type="button"
                            disabled={
                              viewerTotalPages ? viewerPage >= viewerTotalPages : false
                            }
                            onClick={() =>
                              setViewerPage((p) =>
                                viewerTotalPages ? Math.min(viewerTotalPages, p + 1) : p + 1
                              )
                            }
                            title="Next page"
                          >
                            ›
                          </button>
                        </div>
                      )}

                      <button
                        type="button"
                        onClick={() => setZoom((v) => Math.max(50, v - 10))}
                        title="Zoom out"
                      >
                        −
                      </button>
                      <span>{zoom}%</span>
                      <button
                        type="button"
                        onClick={() => setZoom((v) => Math.min(150, v + 10))}
                        title="Zoom in"
                      >
                        +
                      </button>
                      <button
                        type="button"
                        className="viewer-close-btn"
                        onClick={() => setViewerOpen(false)}
                        title="Close document viewer"
                      >
                        ×
                      </button>
                    </div>
                  </div>

                  {previewDocument && !isPreviewDocAttached && (
                    <div className="viewer-unattached-notice">
                      <span>Previewing library document (not attached to this chat).</span>
                      <button
                        className="text-button"
                        disabled={!isDocUsable(previewDocument) || attachingDocs}
                        onClick={() => attachDocumentsToConversation([previewDocument])}
                      >
                        Attach to chat
                      </button>
                    </div>
                  )}

                  {activeEvidence && (
                    <div className="evidence-panel">
                      <div className="evidence-panel-top">
                        <div className="evidence-panel-title">
                          <span className="evidence-counter">
                            Source {activeEvidence.activeIndex + 1} of{" "}
                            {activeEvidence.sources.length}
                          </span>
                          <strong>
                            {activeEvidence.filename} — Page{" "}
                            {activeEvidence.sources[activeEvidence.activeIndex]
                              ?.page_number ||
                              activeEvidence.sources[activeEvidence.activeIndex]?.page ||
                              1}
                          </strong>
                        </div>
                        <div className="evidence-panel-controls">
                          {activeEvidence.sources.length > 1 && (
                            <>
                              <button
                                type="button"
                                className="evidence-nav-btn"
                                disabled={activeEvidence.activeIndex <= 0}
                                onClick={() =>
                                  openSourceEvidence(
                                    activeEvidence.messageId,
                                    activeEvidence.sources,
                                    activeEvidence.activeIndex - 1
                                  )
                                }
                              >
                                ‹ Prev source
                              </button>
                              <button
                                type="button"
                                className="evidence-nav-btn"
                                disabled={
                                  activeEvidence.activeIndex >=
                                  activeEvidence.sources.length - 1
                                }
                                onClick={() =>
                                  openSourceEvidence(
                                    activeEvidence.messageId,
                                    activeEvidence.sources,
                                    activeEvidence.activeIndex + 1
                                  )
                                }
                              >
                                Next source ›
                              </button>
                            </>
                          )}
                          <button
                            type="button"
                            className="text-button"
                            onClick={() => setActiveEvidence(null)}
                            title="Clear evidence highlight"
                          >
                            Clear
                          </button>
                        </div>
                      </div>

                      <div className="evidence-status-row">
                        {activeEvidence.loadingHighlight ? (
                          <span className="evidence-badge loading">
                            Locating and highlighting text in PDF...
                          </span>
                        ) : activeEvidence.highlightError ? (
                          <span className="evidence-badge unavailable">
                            {activeEvidence.highlightError}
                          </span>
                        ) : activeEvidence.matchResult?.matched ? (
                          <span
                            className={`evidence-badge ${
                              activeEvidence.matchResult.match_type === "exact"
                                ? "matched"
                                : "partial"
                            }`}
                          >
                            {activeEvidence.matchResult.match_type === "exact"
                              ? "Highlighted in PDF"
                              : "Partial match highlighted in PDF"}
                            {activeEvidence.matchResult.reason
                              ? ` · ${activeEvidence.matchResult.reason}`
                              : ""}
                          </span>
                        ) : (
                          <span className="evidence-badge unavailable">
                            Exact PDF highlight unavailable
                            {activeEvidence.matchResult?.reason
                              ? ` · ${activeEvidence.matchResult.reason}`
                              : " · Showing retrieved text evidence."}
                          </span>
                        )}
                      </div>

                      {activeEvidence.sources[activeEvidence.activeIndex]?.chunk_text && (
                        <div className="evidence-quote-box">
                          <span className="evidence-quote-label">Retrieved Evidence</span>
                          <p>
                            {activeEvidence.sources[activeEvidence.activeIndex].chunk_text}
                          </p>
                        </div>
                      )}
                    </div>
                  )}

                  <div className="viewer-content">
                    {uploading && !viewUrl && (
                      <div className="viewer-empty">
                        <div className="pdf-icon large">⏳</div>
                        <h3>
                          {uploadProgress
                            ? `Uploading document ${uploadProgress.current} of ${uploadProgress.total}...`
                            : "Uploading documents..."}
                        </h3>
                        <p>Saving and indexing your documents for cross-document search.</p>
                      </div>
                    )}
                    {viewUrl && (
                      <iframe
                        key={`${previewDocumentId || "none"}-${activeEvidence?.highlightId || "plain"}-${viewerPage}-${zoom}`}
                        title="Document preview"
                        src={viewUrl}
                        className="pdf-frame"
                      />
                    )}
                    {!uploading && !viewUrl && (
                      <div className="viewer-empty">
                        <div className="viewer-empty-icon">▤</div>
                        <h3>Your document will appear here</h3>
                        <p>
                          Upload PDFs or select an existing document to preview its contents.
                        </p>
                      </div>
                    )}
                  </div>
                </section>
              )}

              {/* Chat panel */}
              <section className="chat-panel">
                <div className="panel-heading">
                  <div>
                    <span className="panel-icon">✦</span>
                    <strong>AI Assistant</strong>
                  </div>
                  <div className="chat-heading-right">
                    {!viewerOpen && (
                      <button
                        type="button"
                        className="secondary-button viewer-reopen-btn"
                        onClick={() => setViewerOpen(true)}
                      >
                        Show Viewer
                      </button>
                    )}
                    <span className="ai-label">
                      {usableAttachedDocuments.length > 1
                        ? `${usableAttachedDocuments.length} DOCS · RAG`
                        : "RAG POWERED"}
                    </span>
                  </div>
                </div>

                <div className="chat-messages">
                  {messages.length === 0 && (
                    <div className="chat-welcome">
                      <div className="assistant-avatar">✦</div>
                      <h3>What would you like to know?</h3>
                      <p>
                        DocQuery retrieves answers across all documents attached to this
                        conversation and cites the matching document and page for every claim.
                      </p>
                      <div className="suggestion-list">
                        {[
                          "Summarize this document",
                          "What are the main topics across these documents?",
                          "Explain the important findings",
                        ].map((suggestion) => (
                          <button
                            key={suggestion}
                            disabled={!hasUsableDocument || asking}
                            onClick={() => handleSuggestion(suggestion)}
                          >
                            {suggestion} <span>↗</span>
                          </button>
                        ))}
                      </div>
                    </div>
                  )}

                  {messages.map((message) => {
                    const uniqueSources = deduplicateSources(message.sources);

                    return (
                      <div className="conversation" key={message.id}>
                        <div className="user-message">
                          <span className="user-avatar">U</span>
                          <p>{message.question}</p>
                        </div>

                        <div className="assistant-message">
                          <div className="assistant-avatar">✦</div>
                          <div className="assistant-response">
                            {message.loading ? (
                              <div className="typing">
                                <span />
                                <span />
                                <span />
                                <p>
                                  {message.isSummary
                                    ? "Summarizing the selected document..."
                                    : "Searching across your attached documents..."}
                                </p>
                              </div>
                            ) : (
                              <>
                                <p className="answer-text">{message.answer}</p>

                                {uniqueSources.length > 0 && (
                                  <div className="sources">
                                    <strong>Sources used for this answer</strong>
                                    {groupSourcesByDocument(uniqueSources).map((group) => (
                                      <div className="source-doc-group" key={group.key}>
                                        <div className="source-doc-group-header">
                                          <span>▤</span>
                                          <strong>{group.filename}</strong>
                                          <span className="source-doc-count">
                                            {group.items.length}{" "}
                                            {group.items.length === 1 ? "excerpt" : "excerpts"}
                                          </span>
                                        </div>

                                        {group.items.map((source) => {
                                          const isActiveSource =
                                            activeEvidence?.messageId === message.id &&
                                            activeEvidence?.activeIndex === source.flatIndex;
                                          const pageVal = source.page_number ?? source.page;

                                          return (
                                            <button
                                              type="button"
                                              className={`source-item clickable ${
                                                isActiveSource ? "active-source" : ""
                                              }`}
                                              key={`${group.key}-${pageVal ?? "na"}-${source.chunk_id ?? source.flatIndex}`}
                                              onClick={() =>
                                                openSourceEvidence(
                                                  message.id,
                                                  uniqueSources,
                                                  source.flatIndex
                                                )
                                              }
                                              title={`Open ${group.filename}${
                                                pageVal ? ` on Page ${pageVal}` : ""
                                              } and highlight evidence`}
                                            >
                                              <div className="source-item-body">
                                                <div className="source-item-top">
                                                  <span className="source-page-pill">
                                                    {pageVal
                                                      ? `Page ${pageVal}`
                                                      : "Page N/A"}
                                                  </span>
                                                  <span className="view-source-cta">
                                                    {isActiveSource
                                                      ? "Viewing ●"
                                                      : "View Source ↗"}
                                                  </span>
                                                </div>
                                                {source.chunk_text && (
                                                  <p className="source-snippet">
                                                    {source.chunk_text.length > 130
                                                      ? `${source.chunk_text.slice(0, 130)}…`
                                                      : source.chunk_text}
                                                  </p>
                                                )}
                                              </div>
                                            </button>
                                          );
                                        })}
                                      </div>
                                    ))}
                                  </div>
                                )}

                                {!message.failed && (
                                  <div className="message-actions-row">
                                    <button
                                      type="button"
                                      className="copy-button"
                                      onClick={() => copyAnswer(message.answer)}
                                    >
                                      Copy answer
                                    </button>

                                    {message.backendMessageId && (
                                      <div className="feedback-controls">
                                        <button
                                          type="button"
                                          className={`feedback-btn ${
                                            feedbackByMessageId[String(message.backendMessageId)]?.rating === "helpful"
                                              ? "active-helpful"
                                              : ""
                                          }`}
                                          onClick={() =>
                                            submitMessageFeedback(message.backendMessageId, "helpful")
                                          }
                                        >
                                          Helpful
                                        </button>
                                        <button
                                          type="button"
                                          className={`feedback-btn ${
                                            feedbackByMessageId[String(message.backendMessageId)]?.rating === "not_helpful"
                                              ? "active-unhelpful"
                                              : ""
                                          }`}
                                          onClick={() =>
                                            submitMessageFeedback(
                                              message.backendMessageId,
                                              "not_helpful"
                                            )
                                          }
                                        >
                                          Not helpful
                                        </button>
                                      </div>
                                    )}
                                  </div>
                                )}

                                {message.backendMessageId &&
                                  openIssuePickerMessageId === message.backendMessageId && (
                                    <div className="feedback-issue-picker">
                                      <span>Report issue (optional):</span>
                                      {["Inaccurate", "Incomplete", "Wrong citation"].map((tag) => (
                                        <button
                                          key={tag}
                                          type="button"
                                          className="feedback-issue-pill"
                                          onClick={() =>
                                            submitMessageFeedback(
                                              message.backendMessageId,
                                              "not_helpful",
                                              tag
                                            )
                                          }
                                        >
                                          {tag}
                                        </button>
                                      ))}
                                    </div>
                                  )}
                              </>
                            )}
                          </div>
                        </div>
                      </div>
                    );
                  })}

                  <div ref={messagesEndRef} />
                </div>

                <form className="chat-input-area" onSubmit={handleAsk}>
                  <textarea
                    value={question}
                    onChange={(event) => setQuestion(event.target.value)}
                    placeholder={
                      hasUsableDocument
                        ? "Ask anything across your attached documents..."
                        : "Upload or attach a processed document to start asking questions..."
                    }
                    disabled={!hasUsableDocument || asking}
                    rows={2}
                    onKeyDown={(event) => {
                      if (event.key === "Enter" && !event.shiftKey) {
                        event.preventDefault();
                        handleAsk(event);
                      }
                    }}
                  />

                  <div className="input-footer">
                    <span>Answers are retrieved from your attached documents.</span>
                    <button
                      type="submit"
                      disabled={!hasUsableDocument || !question.trim() || asking}
                    >
                      {asking ? "..." : "↑"}
                    </button>
                  </div>
                </form>
              </section>
            </div>
          </section>
          )}
        </div>
      </main>
    </div>
  );
}

export default App;
