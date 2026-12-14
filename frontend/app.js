"use strict";

const $ = (s, root = document) => root.querySelector(s);
const esc = (v = "") => String(v).replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;","'":"&#39;"}[c]));
const formatText = (v = "") => esc(v).replace(/\\([*_#])/g,"$1").replace(/`([^`]+)`/g,"<code>$1</code>").replace(/\*\*(.+?)\*\*/g,"<strong>$1</strong>").replace(/(^|[^*])\*([^*\n]+)\*/g,"$1<em>$2</em>").replace(/^#{1,3}\s+(.+)$/gm,"<strong>$1</strong>").replace(/\n/g,"<br>");
const state = {user:null,page:"overview",sessions:[],kbs:[],messages:[],sessionId:null,turnId:null,lastPrompt:"",lastCapability:"chat",lastKbIds:[],questions:[],assessments:[],memories:[],notebook:[],notebookFilter:"",quizSummary:"",outlineDraft:null,docPreview:null,kbSearchResults:null,homeMode:"chat",modeMenu:false,recentExpanded:false,userMenuOpen:false};

async function api(path, options = {}) {
  const headers = new Headers(options.headers || {});
  if (options.body && !(options.body instanceof FormData) && typeof options.body !== "string") {
    headers.set("Content-Type", "application/json"); options.body = JSON.stringify(options.body);
  }
  const res = await fetch(path, {...options, headers, credentials:"same-origin"});
  const data = res.status === 204 ? null : await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data?.detail || `Lỗi ${res.status}`);
  return data;
}
function toast(text) { const el=$("#toast"); el.textContent=text; el.classList.add("show"); setTimeout(()=>el.classList.remove("show"),2600); }
function setPage(page) { state.page=page; render(); }
function card(title, body, extra="") { return `<section class="card-box"><div class="panel-head"><h2>${title}</h2>${extra}</div>${body}</section>`; }
function optsKbs(multiple=false) { return state.kbs.map(k=>`<option value="${k.id}" ${k.is_default&&!multiple?"selected":""}>${esc(k.name)}${k.is_default?" · mặc định":""}</option>`).join(""); }
function navItem(id, label, icon) { return `<button class="nav-item ${state.page===id?"active":""}" data-page="${id}"><span>${icon}</span>${label}</button>`; }

function loginView() {
  $("#app").innerHTML=`<main class="login-wrap"><section class="login-brand"><div class="logo">✦</div><h1>Tutor-X</h1><p>Không gian học tập của bạn</p></section><section class="login-grid"><form id="loginForm" class="card-box"><h2>Đăng nhập</h2><label class="form-label">Email</label><input class="text-input" name="email" type="email" value="student@tutorx.local" required><label class="form-label">Mật khẩu</label><input class="text-input" name="password" type="password" value="tutorx-demo" required><button class="btn btn-primary wide">Đăng nhập</button><p class="hint">Demo: student@tutorx.local / tutorx-demo</p></form><form id="registerForm" class="card-box"><h2>Tạo tài khoản</h2><label class="form-label">Họ tên</label><input class="text-input" name="full_name"><label class="form-label">Email</label><input class="text-input" name="email" type="email" required><label class="form-label">Mật khẩu (ít nhất 8 ký tự)</label><input class="text-input" name="password" type="password" minlength="8" required><button class="btn btn-secondary wide">Đăng ký</button></form></section></main>`;
}
function sidebarHtml() {
  const nav=[navItem("solve","Giải bài chuyên sâu","∑"),navItem("research","Nghiên cứu chuyên sâu","⌕"),navItem("practice","Câu hỏi luyện tập","✎"),navItem("knowledge","Kho tri thức","▤"),navItem("memory","Bộ nhớ học tập","♧")];
  if(state.user.role==="admin") nav.push(navItem("admin","Quản lý người dùng","♙"));
  const historyHtml=state.recentExpanded?`<div class="history-list">${state.sessions.map(s=>`<div class="history-row ${state.sessionId===s.id?"active":""}"><button type="button" class="history-item ${state.sessionId===s.id?"active":""}" data-action="open-session" data-id="${s.id}" title="${esc(s.title)}"><i></i><span>${esc(s.title)}</span></button><button type="button" class="history-delete" data-action="delete-session" data-id="${s.id}" title="Xóa đoạn chat" aria-label="Xóa đoạn chat">×</button></div>`).join("")||`<div class="history-empty">Chưa có cuộc trò chuyện</div>`}</div>`:"";
  const initial=esc((state.user.full_name||state.user.email).slice(0,1).toUpperCase());
  const displayName=esc(state.user.full_name||state.user.email);
  const userBox=state.userMenuOpen?`<div class="user-menu-box" id="userMenuBox"><div class="user-menu-head"><span class="avatar">${initial}</span><div><b>${displayName}</b><small>${esc(state.user.email)}</small><span class="user-role-tag">${esc(state.user.role==="admin"?"Admin":"Học viên")}</span></div></div><form id="profileNameForm" class="user-menu-form"><label class="form-label">Sửa tên hiển thị</label><input class="text-input" name="full_name" value="${esc(state.user.full_name||"")}" placeholder="Nhập tên của bạn" maxlength="160" required><button class="btn btn-primary">Lưu tên</button></form><div class="user-menu-actions"><button type="button" class="user-menu-btn" data-action="open-account"><span>⚙</span> Tài khoản</button><button type="button" class="user-menu-btn danger" data-action="logout"><span>↗</span> Đăng xuất</button></div></div>`:"";
  return `<aside class="sidebar"><button class="brand brand-home" data-page="overview" title="Về trang chủ"><span class="logo">✦</span><span>Tutor-X</span></button><button class="new-chat" data-action="new-session">＋ <span>Phiên chat mới</span></button><button class="nav-item chat-nav ${state.page==="overview"||state.page==="chat"?"active":""}" data-page="overview"><span>▢</span> Trò chuyện</button><button class="history-toggle" data-action="toggle-recent" aria-expanded="${state.recentExpanded}"><span>GẦN ĐÂY</span><span>${state.recentExpanded?"⌃":"⌄"}</span></button>${historyHtml}<div class="nav-label">HỌC TẬP</div><nav class="nav-menu">${nav.join("")}</nav><div class="sidefoot">${userBox}<button type="button" class="user-chip" data-action="toggle-user-menu" aria-expanded="${state.userMenuOpen}" title="Mở menu người dùng"><span class="avatar">${initial}</span><span><b>${displayName}</b><small>${esc(state.user.role)}</small></span><span class="user-chip-caret">${state.userMenuOpen?"⌃":"⌄"}</span></button></div></aside>`;
}
function renderSidebar() {
  const el=$(".sidebar");
  if(el) el.outerHTML=sidebarHtml();
  else shell();
}
function shell() {
  $("#app").innerHTML=`<div class="shell">${sidebarHtml()}<main class="main-wrapper"><div class="container" id="view"></div></main></div>`;
  renderPage();
}
function overview() {
  const modes=[["chat","▢","Trò chuyện","Hỏi đáp linh hoạt"],["solve","∑","Giải bài","Lập luận từng bước"],["practice","✎","Tạo câu hỏi","Luyện tập theo chủ đề"],["research","⌕","Nghiên cứu","Báo cáo có dàn ý"]];
  const selected=modes.find(x=>x[0]===state.homeMode)||modes[0];
  return `<section class="home-screen"><div class="welcome"><span class="welcome-mark">✦</span><h1>Bạn muốn học gì hôm nay?</h1><p>Đặt câu hỏi — Tutor-X sẽ đồng hành để bạn hiểu sâu hơn.</p></div><div class="home-compose-wrap">${state.modeMenu?`<div class="mode-menu">${modes.map(m=>`<button class="mode-option ${state.homeMode===m[0]?"selected":""}" data-action="home-mode" data-mode="${m[0]}"><span>${m[1]}</span><div><b>${m[2]}</b><small>${m[3]}</small></div></button>`).join("")}</div>`:""}<form id="homeForm" class="home-composer"><textarea name="content" rows="2" placeholder="Bạn muốn tìm hiểu điều gì?" required></textarea><div class="composer-tools"><button type="button" class="mode-trigger" data-action="toggle-mode">${selected[1]} ${selected[2]}⌄</button><label class="kb-tool">▤ <select name="knowledge_base_ids"><option value="">Kho tri thức</option>${optsKbs()}</select></label><span class="composer-spacer"></span><button class="send-button" aria-label="Gửi">↑</button></div></form><div class="home-hint">Chat · giải bài · nghiên cứu · luyện tập · tra cứu tri thức</div></div><div class="home-stats"><span>${state.sessions.length} phiên học</span><span>${state.kbs.length} kho tri thức</span><span>${state.notebook.length} câu hỏi đã lưu</span><span>${state.memories.length} ghi nhớ</span></div></section>`;
}
function sessionList() { return `<div class="session-list">${state.sessions.map(s=>`<div class="list-row"><button class="text-link" data-action="open-session" data-id="${s.id}">${esc(s.title)}</button><button class="icon-btn" aria-label="Xóa phiên" data-action="delete-session" data-id="${s.id}">×</button></div>`).join("")||`<p class="muted">Chưa có phiên.</p>`}</div>`; }
function messageList() { return state.messages.map(m=>`<div class="bubble ${m.role==="user"?"user":"assistant"}"><b>${m.role==="user"?"Bạn":"Tutor-X"}</b><div>${formatText(m.content)}</div></div>`).join("")||`<div class="empty">Bắt đầu bằng câu hỏi của bạn.</div>`; }
function workPage(cap) {
  const solve=cap==="deep_solve", title=solve?"Giải bài chuyên sâu":"Trò chuyện với gia sư";
  const hasAnswer=state.messages.some(m=>m.role==="assistant");
  return `<section class="chat-workspace"><header class="module-header"><div><h1>${title}</h1><p>${state.sessionId?"Đang tiếp tục phiên học":"Bắt đầu cuộc trò chuyện mới"}</p></div><button class="btn btn-secondary" data-action="new-session">＋ Phiên mới</button></header><div class="conversation-pane"><div class="messages" id="messages">${messageList()}</div><div id="turn-live"></div></div><form id="turnForm" class="chat-composer" data-cap="${cap}"><textarea class="text-input" name="content" rows="2" placeholder="${solve?"Nhập đề bài hoặc dán bài làm cần kiểm tra…":"Nhập câu hỏi của bạn…"}"></textarea><div class="composer-tools"><label class="kb-tool">▤ <select name="knowledge_base_ids" aria-label="Chọn kho tri thức"><option value="">Không dùng kho</option>${optsKbs()}</select></label>${solve?`<select name="solve_mode" class="solve-mode-select" aria-label="Chế độ giải"><option value="detail">Giải chi tiết</option><option value="hint">Gợi ý trước</option><option value="verify">Kiểm tra bài làm</option></select><label class="file-chip">📎 Đính kèm đề<input type="file" name="attachment" accept=".pdf,.txt,.md" hidden></label><span id="solveAttachName" class="small"></span>`:""}<span class="composer-spacer"></span>${solve?"":`<button type="button" class="btn btn-secondary" data-action="regenerate" ${state.lastPrompt?"":"disabled"}>Tạo lại</button>`}<button type="button" class="btn btn-secondary" data-action="stop-turn" ${state.turnId?"":"disabled"}>Dừng</button><button class="send-button" aria-label="Gửi">↑</button></div>${solve&&hasAnswer?`<div class="btn-row"><input id="solveFeedback" class="feedback-input" placeholder="Góp ý điều chỉnh lời giải…"><button type="button" class="btn btn-secondary" data-action="adjust-solve">Điều chỉnh lời giải</button></div>`:""}</form></section>`;
}
function renderOutlineEditor() {
  if(!state.outlineDraft) return "";
  return `<form id="outlineForm" class="outline-editor"><div class="panel-head"><h3>Duyệt & chỉnh sửa dàn ý</h3><button type="button" class="btn btn-secondary" data-action="add-outline-item">＋ Thêm mục</button></div>${state.outlineDraft.map((o,i)=>`<div class="outline-item"><div class="outline-item-head"><span>Mục ${i+1}</span>${state.outlineDraft.length>1?`<button type="button" class="icon-btn" data-action="remove-outline-item" data-index="${i}" title="Xóa mục">×</button>`:""}</div><input class="text-input" data-outline="title" data-index="${i}" value="${esc(o.title)}" placeholder="Tiêu đề mục" required><input class="text-input" data-outline="overview" data-index="${i}" value="${esc(o.overview||"")}" placeholder="Mô tả nội dung mục"></div>`).join("")}<div class="btn-row"><button class="btn btn-primary">Xác nhận dàn ý & tạo báo cáo</button></div></form>`;
}
function researchPage() {
  const hasReport=state.messages.some(m=>m.role==="assistant");
  return `<header class="module-header"><div><h1>Nghiên cứu chuyên sâu</h1><p>Tạo chủ đề, duyệt hoặc chỉnh sửa dàn ý rồi nhận báo cáo.</p></div><div class="btn-row">${hasReport?`<button type="button" class="btn btn-secondary" data-action="export-research">↓ Tải báo cáo (.md)</button>`:""}<button type="button" class="btn btn-secondary" data-action="new-research">＋ Nghiên cứu mới</button></div></header><div class="split-workspace"><section class="card-box"><div class="panel-head"><h2>Mô tả nghiên cứu</h2></div><form id="researchForm"><label class="form-label">Chủ đề / câu hỏi nghiên cứu</label><textarea class="text-input" name="content" rows="6" required placeholder="Bạn muốn tìm hiểu điều gì?"></textarea><div class="columns two-col"><label class="form-label">Dạng kết quả<select class="text-input" name="mode"><option value="report">Báo cáo</option><option value="notes">Ghi chú</option><option value="comparison">So sánh</option><option value="learning_path">Lộ trình học</option></select></label><label class="form-label">Độ sâu<select class="text-input" name="depth"><option>quick</option><option selected>standard</option><option>deep</option></select></label></div><label class="form-label">Kho tri thức<select class="text-input" name="knowledge_base_ids"><option value="">Không dùng</option>${optsKbs()}</select></label><div class="btn-row"><button class="btn btn-primary">✦ Tạo dàn ý</button><button type="button" class="btn btn-danger" data-action="stop-turn" ${state.turnId?"":"disabled"}>Dừng</button></div></form></section><section class="result-pane"><div class="messages" id="messages">${messageList()}</div><div id="turn-live">${renderOutlineEditor()}</div></section></div>`;
}
function notebookCardHtml(q) {
  const cats=(q.categories||[]).map(c=>`<span class="tag-pill">${esc(c)}</span>`).join("");
  const opts=Object.entries(q.options||{}).map(([k,v])=>`<div>${esc(k)}. ${esc(v)}</div>`).join("");
  return `<div class="saved-question"><b>${esc(q.question)}</b><div class="small">${esc(q.difficulty||"")} · ${esc(q.question_type||"")} ${cats}</div><details><summary>Xem đáp án & giải thích</summary>${opts}<p><b>Đáp án:</b> ${esc(q.correct_answer||"(chưa có)")}</p><p class="hint">${esc(q.explanation||"")}</p></details><div class="btn-row"><button class="btn btn-secondary" data-action="follow-question" data-question="${esc(q.question)}">Hỏi tiếp</button><button class="btn btn-danger" data-action="delete-question" data-id="${q.id}">Xóa</button></div></div>`;
}
function practicePage() {
  const cats=[...new Set(state.notebook.flatMap(q=>q.categories||[]))];
  const saved=state.notebook.filter(q=>!state.notebookFilter||(q.categories||[]).includes(state.notebookFilter));
  const attempts=state.assessments.slice(0,5).map(a=>`<div class="list-row"><span>${esc(a.topic)}</span><b>${a.score}/${a.total}</b></div>`).join("");
  return `<section class="hero"><div><h1>Sinh câu hỏi luyện tập</h1><p>Tạo câu hỏi theo chủ đề hoặc từ PDF, làm bài, chấm điểm và lưu vào sổ tay.</p></div><a class="btn btn-secondary" href="/assets/sample-exam.pdf" download>↓ Tải đề mẫu PDF</a></section><div class="columns two-col"><section>${card("Tạo bộ câu hỏi",`<form id="quizForm"><label class="form-label">Chủ đề</label><input class="text-input" name="topic" placeholder="Ví dụ: Cơ sở dữ liệu quan hệ"><div class="columns three-col"><label class="form-label">Số câu<input class="text-input" name="count" type="number" min="1" max="20" value="5"></label><label class="form-label">Độ khó<select class="text-input" name="difficulty"><option>Dễ</option><option selected>Trung bình</option><option>Khó</option></select></label><label class="form-label">Dạng<select class="text-input" name="type"><option value="choice">Trắc nghiệm</option><option value="concept">Khái niệm</option><option value="fill_in_blank">Điền khuyết</option><option value="open_ended">Tự luận</option></select></label></div><label class="form-label">Kho tri thức<select class="text-input" name="knowledge_base_ids"><option value="">Không dùng</option>${optsKbs()}</select></label><label class="form-label">PDF tài liệu / đề mẫu (không bắt buộc)<input class="text-input" type="file" name="pdf" accept="application/pdf"></label><button class="btn btn-primary">Sinh câu hỏi</button></form><div id="turn-live"></div><div id="quizResults"></div>`)}${attempts?card("Lịch sử làm bài gần đây",attempts):""}</section><aside>${card(`Sổ tay câu hỏi (${saved.length})`,(cats.length?`<select class="text-input" id="notebookFilter"><option value="">Tất cả danh mục</option>${cats.map(c=>`<option value="${esc(c)}" ${state.notebookFilter===c?"selected":""}>${esc(c)}</option>`).join("")}</select>`:"")+(saved.map(notebookCardHtml).join("")||`<p class="muted">Chưa lưu câu hỏi nào.</p>`))}</aside></div>`;
}
function knowledgePage() {
  return `<section class="hero"><div><h1>Kho tri thức</h1><p>Tải tài liệu, xem trước nội dung đã tách đoạn, cấu hình và thử truy vấn RAG.</p></div></section><div class="columns two-col"><section>${card("Tạo kho tri thức",`<form id="createKbForm"><label class="form-label">Tên kho</label><input class="text-input" name="name" placeholder="Ví dụ: Giáo trình Hệ CSDL" required><label class="form-label">Loại RAG<select class="text-input" name="rag_provider"><option value="local">Local (PDF/TXT/MD + Embedding)</option><option value="lightrag-server">External LightRAG Server</option></select></label><input class="text-input" name="server_url" placeholder="URL LightRAG (chỉ nhập nếu chọn External LightRAG)"><button class="btn btn-primary">Tạo kho</button></form>`)}${card("Các kho của tôi",state.kbs.map(k=>`<div class="kb-row"><div><b>${esc(k.name)}</b><small>${k.document_count} tài liệu · ${esc(k.rag_provider)}${k.is_default?" · Mặc định":""}</small></div><div class="btn-row"><button class="btn btn-secondary" data-action="manage-kb" data-id="${k.id}">Quản lý</button><button class="btn btn-secondary" data-action="default-kb" data-id="${k.id}">Mặc định</button><button class="btn btn-danger" data-action="delete-kb" data-id="${k.id}">Xóa</button></div></div>`).join("")||`<p class="muted">Chưa có kho tri thức.</p>`)}</section><section id="kbManage">${state.selectedKb?kbManageView():card("Quản lý tài liệu",`<p>Chọn một kho để tải tài liệu, xem trước nội dung và cấu hình RAG.</p>`)}</section></div>`;
}
function kbManageView() {
  const k=state.selectedKb;
  const preview=state.docPreview&&state.docPreview.kbId===k.id?`<div class="doc-preview-box"><div class="panel-head"><b>Xem trước: ${esc(state.docPreview.title)} (${state.docPreview.chunk_count} đoạn)</b><button type="button" class="icon-btn" data-action="close-preview">×</button></div>${esc(state.docPreview.preview||"(Không có văn bản)")}</div>`:"";
  const searchOut=state.kbSearchResults&&state.kbSearchResults.kbId===k.id?(state.kbSearchResults.items.map(h=>`<div class="search-hit"><b>${esc(h.title)}</b> <small>(đoạn ${h.chunk_index+1} · điểm ${h.score})</small><div>${esc(h.content.slice(0,260))}…</div></div>`).join("")+(state.kbSearchResults.external_response?`<div class="search-hit"><b>LightRAG:</b> ${esc(state.kbSearchResults.external_response)}</div>`:"")||`<p class="muted">Không tìm thấy đoạn phù hợp.</p>`):"";
  return card(`Kho: ${esc(k.name)}`,`<form id="uploadForm"><label class="form-label">Tải PDF, TXT hoặc Markdown (tối đa 20 MB/tệp)</label><input class="text-input" name="files" type="file" accept=".pdf,.txt,.md" multiple required><button class="btn btn-primary">Tải lên và lập chỉ mục</button></form><h3>Tài liệu (${(state.documents||[]).length})</h3>${(state.documents||[]).map(d=>`<div class="list-row"><div><b>${esc(d.title)}</b><small class="small"> · ${esc(d.processing_status)} · ${d.chunk_count||0} đoạn · ${Math.max(1,Math.round((d.char_count||0)/1024))} KB</small></div><div class="btn-row"><button type="button" class="btn btn-secondary" data-action="preview-doc" data-kb="${k.id}" data-id="${d.id}">Xem</button><button type="button" class="btn btn-danger" data-action="delete-doc" data-kb="${k.id}" data-id="${d.id}">Xóa</button></div></div>`).join("")||`<p class="muted">Chưa có tài liệu.</p>`}${preview}<hr><form id="kbSearchForm" class="inline-form"><input class="text-input" name="query" placeholder="Nhập từ khóa để kiểm tra truy vấn RAG…" required><button class="btn btn-secondary">Thử tìm</button></form>${searchOut}<hr><form id="kbConfigForm"><h3>RAG và Embedding</h3><label class="form-label">RAG provider<select class="text-input" name="rag_provider"><option value="local" ${k.rag_provider!=="lightrag-server"?"selected":""}>Local</option><option value="lightrag-server" ${k.rag_provider==="lightrag-server"?"selected":""}>LightRAG</option></select></label><label class="form-label">LightRAG URL<input class="text-input" name="external_server_url" value="${esc(k.external_server_url||"")}"></label><label class="form-label">LightRAG API key<input class="text-input" name="external_api_key" type="password" placeholder="${k.has_external_api_key?"Đã lưu; để trống để giữ":"API key"}"></label><label class="form-label">Embedding base URL<input class="text-input" name="embedding_base_url" value="${esc(k.embedding_base_url||"")}"></label><label class="form-label">Embedding model<input class="text-input" name="embedding_model" value="${esc(k.embedding_model||"")}"></label><label class="form-label">Embedding API key<input class="text-input" name="embedding_api_key" type="password" placeholder="${k.has_embedding_api_key?"Đã lưu; để trống để giữ":"API key"}"></label><button class="btn btn-primary">Lưu cấu hình</button></form><details><summary>Liên kết thư mục trên máy backend</summary><form id="folderForm"><input class="text-input" name="folder_path" placeholder="Đường dẫn trong thư mục được cho phép"><button class="btn btn-secondary">Liên kết thư mục</button></form></details>`);
}
function memoryPage() {
  return `<section class="hero"><div><h1>Bộ nhớ học tập</h1><p>Lưu trữ mục tiêu, trình độ và tự động tổng hợp từ lịch sử học tập.</p></div><button class="btn btn-primary" data-action="update-memory">✦ Cập nhật từ lịch sử</button></section>${card("Thêm hoặc cập nhật danh mục ghi nhớ",`<form id="createMemoryForm"><label class="form-label">Danh mục</label><input class="text-input" name="category" list="memoryCategories" placeholder="Ví dụ: Mục tiêu học tập" required><datalist id="memoryCategories"><option value="Mục tiêu học tập"><option value="Trình độ hiện tại"><option value="Điểm yếu cần cải thiện"><option value="Phong cách học"></datalist><label class="form-label">Nội dung ghi nhớ</label><textarea class="text-input" name="memory_content" rows="3" placeholder="Ghi chú thông tin để Tutor-X cá nhân hóa câu trả lời…" required></textarea><button class="btn btn-primary">Thêm ghi nhớ</button></form>`)}${state.memories.map(m=>`<form class="card-box" data-form="memory" data-id="${m.id}"><div class="panel-head"><label class="form-label" style="margin:0">${esc(m.category)}</label><small class="small">${m.updated_at?new Date(m.updated_at*1000).toLocaleString("vi-VN"):""}</small></div><textarea class="text-input" name="memory_content" rows="4">${esc(m.memory_content)}</textarea><div class="btn-row"><button class="btn btn-primary">Lưu chỉnh sửa</button><button type="button" class="btn btn-danger" data-action="delete-memory" data-id="${m.id}">Xóa bộ nhớ</button></div></form>`).join("")||`<div class="empty">Chưa có bộ nhớ. Hãy thêm ghi nhớ thủ công hoặc trò chuyện rồi bấm Cập nhật từ lịch sử.</div>`}`;
}
function notebookPage() { return `<section class="hero"><div><h1>Sổ tay câu hỏi</h1><p>Câu hỏi đã lưu từ các lượt luyện tập.</p></div></section>${state.notebook.map(notebookCardHtml).join("")||`<div class="empty">Sổ tay đang trống.</div>`}`; }
function accountPage() { return `<section class="hero"><div><h1>Tài khoản</h1><p>${esc(state.user.full_name||state.user.email)} · ${esc(state.user.email)} · ${esc(state.user.role)}</p></div><button type="button" class="btn btn-danger" data-action="logout">↗ Đăng xuất</button></section>${card("Thông tin cá nhân",`<form id="accountProfileForm"><label class="form-label">Tên hiển thị</label><div class="inline-form"><input class="text-input" name="full_name" value="${esc(state.user.full_name||"")}" placeholder="Nhập tên của bạn" maxlength="160" required><button class="btn btn-primary">Lưu tên</button></div></form>`)}${state.user.role==="admin"?card("Quản lý người dùng",`<form id="newUserForm" class="inline-form"><input class="text-input" name="email" type="email" placeholder="Email" required><input class="text-input" name="password" type="password" placeholder="Mật khẩu (8+ ký tự)" minlength="8" required><input class="text-input" name="full_name" placeholder="Họ tên"><select class="text-input" name="role"><option>student</option><option>admin</option></select><button class="btn btn-primary">Tạo người dùng</button></form><div id="usersList"></div>`):""}`; }
function renderPage() {
  const pages={overview,chat:()=>workPage("chat"),solve:()=>workPage("deep_solve"),research:researchPage,practice:practicePage,knowledge:knowledgePage,memory:memoryPage,notebook:notebookPage,account:accountPage,admin:accountPage};
  $("#view").innerHTML=(pages[state.page]||overview)();
  if(state.page==="practice") renderQuizResults();
  if(state.page==="knowledge"&&state.selectedKb) loadDocuments(state.selectedKb.id);
  if(state.page==="account"&&state.user.role==="admin") loadUsers();
}
async function refreshData() {
  const [sessions,kbs,mem,notebook,assessments]=await Promise.all([api("/api/sessions"),api("/api/knowledge-bases"),api("/api/memory"),api("/api/question-notebook"),api("/api/assessments")]);
  state.sessions=sessions.sessions||[]; state.kbs=kbs.items||[]; state.memories=mem.items||[]; state.notebook=notebook.items||[]; state.assessments=assessments.items||[];
}
async function loadSession(id,navigate=false) { state.sessionId=id; state.messages=(await api(`/api/sessions/${id}`)).messages||[];if(navigate){const lastCap=state.messages.at(-1)?.capability;state.page=lastCap==="deep_solve"?"solve":(lastCap==="deep_research"?"research":"chat");}renderSidebar();renderPage();requestAnimationFrame(()=>{const pane=$(".conversation-pane");if(pane)pane.scrollTop=pane.scrollHeight;}); }
async function loadDocuments(id) { state.documents=(await api(`/api/knowledge-bases/${id}/files`)).items||[]; }
async function startTurn(capability, content, config={}, ids=[], attachmentText="", attachmentName="") {
  state.lastPrompt=content; state.lastCapability=capability; state.lastKbIds=ids; state.outlineDraft=null;
  const showInMessages=["chat","deep_solve","deep_research"].includes(capability);
  if(showInMessages){
    state.messages.push({role:"user",content,capability});
    renderPage();
    requestAnimationFrame(()=>{const pane=$(".conversation-pane,.result-pane");if(pane)pane.scrollTop=pane.scrollHeight;});
  }
  try{
    const result=await api("/api/turns",{method:"POST",body:{session_id:state.sessionId,capability,content,config,knowledge_base_ids:ids,attachment_text:attachmentText,attachment_name:attachmentName}});
    state.sessionId=result.session_id; state.turnId=result.turn_id; renderPage();
    requestAnimationFrame(()=>{const pane=$(".conversation-pane,.result-pane");if(pane)pane.scrollTop=pane.scrollHeight;});
    await watchTurn();
  }catch(err){
    if(showInMessages){state.messages.pop();renderPage();}
    throw err;
  }
}
async function watchTurn() {
  const id=state.turnId; if(!id)return;
  let after=0, chunks="", currentStage="Đang xử lý…";
  for (;;) {
    const t=await api(`/api/turns/${id}?after=${after}`); const box=$("#turn-live");
    for(const event of t.events){after=Math.max(after,event.id||after);if(event.type==="content")chunks+=event.content;if(event.type==="stage"&&event.content)currentStage=event.content;}
    if(["awaiting_reply","awaiting_outline"].includes(t.status)){
      state.turnId=id;
      if(t.status==="awaiting_outline"){state.outlineDraft=(t.outline||[]).map(o=>({...o}));if(box)box.innerHTML=`<div class="status-line">${esc(currentStage)}</div>`+renderOutlineEditor();}
      else if(box)box.innerHTML=`<div class="status-line">${esc(currentStage)}</div><form id="replyForm"><label class="form-label">Bổ sung yêu cầu</label><input class="text-input" name="content" required><button class="btn btn-primary">Gửi làm rõ</button></form>`;
      return;
    }
    if(box){box.innerHTML=`<div class="status-line">${esc(currentStage)} · ${esc(t.status)}</div><div class="answer-box">${formatText(chunks)}</div>`;const pane=box.closest(".conversation-pane");if(pane)pane.scrollTop=pane.scrollHeight;}
    if(["completed","cancelled","failed"].includes(t.status)){state.turnId=null;state.outlineDraft=null;if(t.status==="failed")toast(t.events.find(e=>e.type==="error")?.content||"Lượt xử lý thất bại");state.questions=t.questions||[];state.quizSummary="";await refreshData();renderSidebar();if(state.sessionId&&state.page!=="practice")await loadSession(state.sessionId);else renderPage();if(state.page==="practice")renderQuizResults();return;}
    await new Promise(r=>setTimeout(r,650));
  }
}
function renderQuizResults(){
  const el=$("#quizResults");if(!el)return;
  if(!state.questions.length){el.innerHTML="";return;}
  el.innerHTML=(state.quizSummary?`<div class="quiz-summary">${esc(state.quizSummary)}</div>`:"")+state.questions.map((q,i)=>{const choices=Object.entries(q.options||{});return `<article class="question-card"><h3>${i+1}. ${esc(q.question)}</h3><small class="small">${esc(q.difficulty||"")} · ${esc(q.question_type||"")}</small>${choices.length?choices.map(([k,v])=>`<label class="option"><input type="radio" name="q${i}" value="${esc(k)}"> ${esc(k)}. ${esc(v)}</label>`).join(""):`<input class="text-input" id="answer${i}" placeholder="Nhập câu trả lời của bạn">`}<div class="btn-row"><button type="button" class="btn btn-secondary" data-action="check-answer" data-index="${i}">Kiểm tra</button><input class="text-input" id="saveCat${i}" style="max-width:160px;margin:0" placeholder="Nhãn (vd: Chương 1)"><button type="button" class="btn btn-primary" data-action="save-question" data-index="${i}">Lưu vào sổ tay</button></div><p class="hint">${esc(q.explanation||"")}</p><p id="check${i}" class="hint"></p></article>`}).join("")+`<div class="btn-row"><button type="button" class="btn btn-primary" data-action="submit-quiz">✓ Chấm toàn bộ & Lưu kết quả</button></div>`;
}
async function loadUsers(){const users=await api("/api/auth/users");const el=$("#usersList");if(el)el.innerHTML=users.map(u=>`<div class="list-row"><span>${esc(u.email)} · ${esc(u.role)}</span><div><button class="btn btn-secondary" data-action="role-user" data-id="${u.id}" data-role="${u.role}">Đổi vai trò</button><button class="btn btn-danger" data-action="delete-user" data-id="${u.id}">Xóa</button></div></div>`).join("");}

document.addEventListener("click",async e=>{
  if(state.userMenuOpen&&!e.target.closest(".sidefoot")){state.userMenuOpen=false;renderSidebar();}
  const nav=e.target.closest("[data-page]"); if(nav){state.userMenuOpen=false;state.page=nav.dataset.page;renderSidebar();renderPage();return;}
  const b=e.target.closest("[data-action]");if(!b)return;const id=b.dataset.id;
  try{switch(b.dataset.action){
    case"toggle-mode":{const draft=$("#homeForm textarea")?.value;state.modeMenu=!state.modeMenu;renderPage();if(draft!==undefined)$("#homeForm textarea").value=draft;break;}
    case"home-mode":{const draft=$("#homeForm textarea")?.value;state.homeMode=b.dataset.mode;state.modeMenu=false;renderPage();if(draft!==undefined)$("#homeForm textarea").value=draft;break;}
    case"toggle-recent":state.recentExpanded=!state.recentExpanded;renderSidebar();break;
    case"toggle-user-menu":state.userMenuOpen=!state.userMenuOpen;renderSidebar();break;
    case"open-account":state.userMenuOpen=false;state.page="account";renderSidebar();renderPage();break;
    case"logout":state.userMenuOpen=false;await api("/api/auth/logout",{method:"POST"});state.user=null;loginView();break;
    case"new-session":state.sessionId=null;state.messages=[];state.page="overview";shell();break;
    case"open-session":await loadSession(id,true);break;
    case"delete-session":{await api(`/api/sessions/${id}`,{method:"DELETE"});const active=state.sessionId===id;if(active){state.sessionId=null;state.messages=[];state.turnId=null;}await refreshData();renderSidebar();if(active||state.page==="overview")renderPage();toast("Đã xóa đoạn chat");break;}
    case"stop-turn":if(state.turnId){await api(`/api/turns/${state.turnId}/cancel`,{method:"POST"});if(state.outlineDraft){state.outlineDraft=null;await watchTurn();}}break;
    case"regenerate":await startTurn("chat",state.lastPrompt,{},state.lastKbIds);break;
    case"adjust-solve":{const note=$("#solveFeedback")?.value.trim()||"";if(note){$("#solveFeedback").value="";await startTurn("deep_solve",`Điều chỉnh lời giải theo góp ý: ${note}`,{solve_mode:"detail"},state.lastKbIds);}break;}
    case"new-research":state.sessionId=null;state.messages=[];state.turnId=null;state.outlineDraft=null;renderSidebar();renderPage();break;
    case"add-outline-item":if(state.outlineDraft){state.outlineDraft.push({title:"Mục mới",overview:""});$("#turn-live").innerHTML=`<div class="status-line">Chờ học viên xác nhận dàn ý</div>`+renderOutlineEditor();}break;
    case"remove-outline-item":if(state.outlineDraft&&state.outlineDraft.length>1){state.outlineDraft.splice(+b.dataset.index,1);$("#turn-live").innerHTML=`<div class="status-line">Chờ học viên xác nhận dàn ý</div>`+renderOutlineEditor();}break;
    case"export-research":{const md=state.messages.filter(m=>m.role==="assistant").map(m=>m.content).join("\n\n---\n\n");const blob=new Blob([md],{type:"text/markdown;charset=utf-8"});const a=document.createElement("a");a.href=URL.createObjectURL(blob);a.download="tutorx-research.md";a.click();URL.revokeObjectURL(a.href);break;}
    case"check-answer":{const i=+b.dataset.index,q=state.questions[i],a=$(`input[name="q${i}"]:checked`)?.value||$(`#answer${i}`)?.value.trim()||"",ok=a&&a.toLowerCase()===String(q.correct_answer||"").trim().toLowerCase(),out=$(`#check${i}`);out.className=ok?"hint check-ok":"hint check-info";out.textContent=ok?"✓ Chính xác!":"Đáp án gợi ý: "+(q.correct_answer||"xem giải thích phía trên");break;}
    case"submit-quiz":{let score=0;const attempted=state.questions.map((q,i)=>{const a=$(`input[name="q${i}"]:checked`)?.value||$(`#answer${i}`)?.value.trim()||"",ok=Boolean(a&&a.toLowerCase()===String(q.correct_answer||"").trim().toLowerCase());if(ok)score++;const out=$(`#check${i}`);if(out){out.className=ok?"hint check-ok":"hint check-info";out.textContent=ok?"✓ Chính xác!":"Đáp án gợi ý: "+(q.correct_answer||"xem giải thích");}return {...q,user_answer:a,is_correct:ok};});await api("/api/assessments",{method:"POST",body:{session_id:state.sessionId,topic:state.lastPrompt||"Bài luyện tập",questions:attempted,score,total:state.questions.length}});state.quizSummary=`Kết quả: đúng ${score}/${state.questions.length} câu (${Math.round(score*100/Math.max(1,state.questions.length))}%) — đã lưu lịch sử.`;await refreshData();renderQuizResults();toast("Đã chấm và lưu kết quả");break;}
    case"save-question":{const i=+b.dataset.index,q=state.questions[i],cat=$(`#saveCat${i}`)?.value.trim();await api("/api/question-notebook",{method:"POST",body:{...q,session_id:state.sessionId,categories:cat?cat.split(",").map(x=>x.trim()).filter(Boolean):[]}});await refreshData();renderPage();toast("Đã lưu câu hỏi");break;}
    case"delete-question":await api(`/api/question-notebook/${id}`,{method:"DELETE"});await refreshData();renderPage();break;
    case"follow-question":state.page="chat";renderSidebar();renderPage();await startTurn("chat","Giải thích thêm câu hỏi: "+b.dataset.question);break;
    case"update-memory":{b.disabled=true;b.textContent="Đang tổng hợp…";try{await api("/api/memory/update",{method:"POST"});await refreshData();renderPage();toast("Đã cập nhật bộ nhớ");}finally{b.disabled=false;}break;}
    case"delete-memory":await api(`/api/memory/${id}`,{method:"DELETE"});await refreshData();renderPage();break;
    case"manage-kb":state.selectedKb=state.kbs.find(k=>String(k.id)===id);state.docPreview=null;state.kbSearchResults=null;state.page="knowledge";state.documents=(await api(`/api/knowledge-bases/${id}/files`)).items||[];state.selectedKb.config=await api(`/api/knowledge-bases/${id}/config`);Object.assign(state.selectedKb,state.selectedKb.config);renderPage();break;
    case"default-kb":await api(`/api/knowledge-bases/default/${id}`,{method:"PUT"});await refreshData();renderPage();toast("Đã đặt kho mặc định");break;
    case"delete-kb":await api(`/api/knowledge-bases/${id}`,{method:"DELETE"});if(state.selectedKb&&String(state.selectedKb.id)===id)state.selectedKb=null;await refreshData();renderPage();break;
    case"preview-doc":{const doc=await api(`/api/knowledge-bases/${b.dataset.kb}/files/${id}`);state.docPreview={...doc,kbId:+b.dataset.kb};renderPage();break;}
    case"close-preview":state.docPreview=null;renderPage();break;
    case"delete-doc":await api(`/api/knowledge-bases/${b.dataset.kb}/files/${id}`,{method:"DELETE"});if(state.docPreview&&String(state.docPreview.id)===id)state.docPreview=null;await Promise.all([loadDocuments(b.dataset.kb),refreshData()]);renderPage();break;
    case"role-user":await api(`/api/auth/users/${id}/role`,{method:"PUT",body:{role:b.dataset.role==="admin"?"student":"admin"}});await loadUsers();break;
    case"delete-user":await api(`/api/auth/users/${id}`,{method:"DELETE"});await loadUsers();break;
  }}catch(err){toast(err.message);}
});

document.addEventListener("submit",async e=>{
  const f=e.target;if(!(f instanceof HTMLFormElement))return;e.preventDefault();const d=new FormData(f);
  try{
    if(f.id==="loginForm"){const r=await api("/api/auth/login",{method:"POST",body:Object.fromEntries(d)});state.user=r.user;await refreshData();shell();return;}
    if(f.id==="registerForm"){await api("/api/auth/register",{method:"POST",body:Object.fromEntries(d)});toast("Tạo tài khoản thành công; hãy đăng nhập.");return;}
    if(f.id==="profileNameForm"||f.id==="accountProfileForm"){const name=d.get("full_name").trim();if(!name)throw new Error("Tên hiển thị không được để trống.");state.user=await api("/api/auth/me",{method:"PUT",body:{full_name:name}});renderSidebar();if(state.page==="account")renderPage();toast("Đã cập nhật tên");return;}
    if(f.id==="homeForm"){const content=d.get("content").trim(),kb=+d.get("knowledge_base_ids")||0,mode=state.homeMode;state.modeMenu=false;if(mode==="chat"){state.page="chat";renderPage();await startTurn("chat",content,{},kb?[kb]:[]);}else if(mode==="solve"){state.page="solve";renderPage();await startTurn("deep_solve",content,{},kb?[kb]:[]);}else if(mode==="research"){state.page="research";renderPage();await startTurn("deep_research",content,{mode:"report",depth:"standard"},kb?[kb]:[]);}else{state.page="practice";renderPage();const topic=content;await startTurn("deep_question",topic,{num_questions:5,difficulty:"Trung bình",question_types:["choice"]},kb?[kb]:[]);}return;}
    if(f.id==="turnForm"){const cap=f.dataset.cap,kb=+d.get("knowledge_base_ids")||0,ids=kb?[kb]:[],cfg=cap==="deep_solve"?{solve_mode:d.get("solve_mode")||"detail"}:{};let text="",fname="",prompt=(d.get("content")||"").trim();const file=f.elements.attachment?.files?.[0];if(file?.size){fname=file.name;if(fname.toLowerCase().endsWith(".pdf")){const form=new FormData();form.append("file",file);text=(await api("/api/extract-text",{method:"POST",body:form})).text;}else text=await file.text();prompt=prompt?`${prompt}\n[Đính kèm: ${fname}]`:`Giải bài trong tài liệu ${fname}`;}if(!prompt)throw new Error("Vui lòng nhập nội dung hoặc đính kèm tệp.");await startTurn(cap,prompt,cfg,ids,text,fname);return;}
    if(f.id==="researchForm"){const kb=+d.get("knowledge_base_ids")||0;await startTurn("deep_research",d.get("content"),{mode:d.get("mode"),depth:d.get("depth")},kb?[kb]:[]);return;}
    if(f.id==="replyForm"){await api(`/api/turns/${state.turnId}/reply`,{method:"POST",body:{content:d.get("content")}});$("#turn-live").innerHTML="<div class='status-line'>Đang tiếp tục…</div>";watchTurn();return;}
    if(f.id==="outlineForm"){const outline=(state.outlineDraft||[]).filter(x=>x.title.trim());if(!outline.length)throw new Error("Dàn ý cần ít nhất 1 mục.");await api(`/api/turns/${state.turnId}/confirm-outline`,{method:"POST",body:{outline}});state.outlineDraft=null;$("#turn-live").innerHTML="<div class='status-line'>Đang nghiên cứu…</div>";watchTurn();return;}
    if(f.id==="quizForm"){let text="",topic=d.get("topic").trim();const file=d.get("pdf");if(file?.size){const form=new FormData();form.append("file",file);const x=await api("/api/extract-text",{method:"POST",body:form});text=x.text;topic=topic?`${topic} (${file.name})`:`Tạo câu hỏi từ ${file.name}`;}if(!topic)throw new Error("Nhập chủ đề hoặc chọn PDF mẫu.");const kb=+d.get("knowledge_base_ids")||0;state.questions=[];state.quizSummary="";await startTurn("deep_question",topic,{num_questions:+d.get("count"),difficulty:d.get("difficulty"),question_types:[d.get("type")]},kb?[kb]:[],text,file?.name||"");return;}
    if(f.id==="createKbForm"){const provider=d.get("rag_provider")||"local",url=(d.get("server_url")||"").trim();if(provider==="lightrag-server"){await api("/api/knowledge-bases/connect-lightrag-server",{method:"POST",body:{name:d.get("name"),server_url:url}});}else{const form=new FormData();form.append("name",d.get("name"));form.append("rag_provider","local");await api("/api/knowledge-bases",{method:"POST",body:form});}await refreshData();renderPage();toast("Đã tạo kho");return;}
    if(f.id==="uploadForm"){const btn=f.querySelector("button");btn.disabled=true;btn.textContent="Đang xử lý…";try{const form=new FormData();[...d.getAll("files")].forEach(x=>form.append("files",x));await api(`/api/knowledge-bases/${state.selectedKb.id}/upload`,{method:"POST",body:form});await Promise.all([loadDocuments(state.selectedKb.id),refreshData()]);renderPage();toast("Đã tải tài liệu");}finally{btn.disabled=false;}return;}
    if(f.id==="kbSearchForm"){const r=await api(`/api/knowledge-bases/${state.selectedKb.id}/search`,{method:"POST",body:{query:d.get("query")}});state.kbSearchResults={...r,kbId:state.selectedKb.id};renderPage();return;}
    if(f.id==="kbConfigForm"){const v=Object.fromEntries(d);if(!v.external_api_key&&state.selectedKb.has_external_api_key)v.external_api_key="__KEEP__";if(!v.embedding_api_key&&state.selectedKb.has_embedding_api_key)v.embedding_api_key="__KEEP__";await api(`/api/knowledge-bases/${state.selectedKb.id}/config`,{method:"PUT",body:v});Object.assign(state.selectedKb,await api(`/api/knowledge-bases/${state.selectedKb.id}/config`));await refreshData();renderPage();toast("Đã lưu cấu hình");return;}
    if(f.id==="folderForm"){const r=await api(`/api/knowledge-bases/${state.selectedKb.id}/link-folder`,{method:"POST",body:{folder_path:d.get("folder_path")}});await Promise.all([loadDocuments(state.selectedKb.id),refreshData()]);renderPage();toast(`Đã liên kết ${r.files_linked} tài liệu`);return;}
    if(f.id==="createMemoryForm"){await api("/api/memory",{method:"POST",body:{category:d.get("category"),memory_content:d.get("memory_content")}});await refreshData();renderPage();toast("Đã thêm ghi nhớ");return;}
    if(f.dataset.form==="memory"){await api(`/api/memory/${f.dataset.id}`,{method:"PUT",body:{memory_content:d.get("memory_content")}});await refreshData();toast("Đã lưu bộ nhớ");return;}
    if(f.id==="newUserForm"){await api("/api/auth/users",{method:"POST",body:Object.fromEntries(d)});f.reset();await loadUsers();toast("Đã tạo tài khoản");}
  }catch(err){toast(err.message);}
});

document.addEventListener("input",e=>{
  const field=e.target.dataset?.outline;
  if(field&&state.outlineDraft){state.outlineDraft[+e.target.dataset.index][field]=e.target.value;}
});
document.addEventListener("change",e=>{
  if(e.target.id==="notebookFilter"){state.notebookFilter=e.target.value;renderPage();}
  if(e.target.matches('#turnForm input[name="attachment"]')){$("#solveAttachName").textContent=e.target.files?.[0]?.name||"";}
});

document.addEventListener("keydown",e=>{
  if(e.key!=="Enter"||e.shiftKey||e.isComposing||e.keyCode===229)return;
  if(e.target.matches("#homeForm textarea, #turnForm textarea")){e.preventDefault();e.target.form.requestSubmit();}
});

async function boot(){try{state.user=await api("/api/auth/me");await refreshData();shell();}catch{loginView();}}
boot();
