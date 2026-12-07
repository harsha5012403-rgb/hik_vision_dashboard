/**
 * HikCentral Student Enrollment Dashboard Client
 */

document.addEventListener('DOMContentLoaded', () => {
  // Initialize Lucide icons
  if (window.lucide) {
    window.lucide.createIcons();
  }

  // State
  let currentPhotoBase64 = null;
  let enrolledStudents = [];
  let webcamStream = null;
  let currentOrgCode = '';

  // Elements
  const statusBadge = document.getElementById('statusBadge');
  const statusText = document.getElementById('statusText');
  const btnCheckStatus = document.getElementById('btnCheckStatus');
  const diagnosticBanner = document.getElementById('diagnosticBanner');
  const targetOrgLabel = document.getElementById('targetOrgLabel');
  const targetOrgCode = document.getElementById('targetOrgCode');
  const orgFilterLabel = document.getElementById('orgFilterLabel');

  const enrollForm = document.getElementById('enrollForm');
  const btnSubmit = document.getElementById('btnSubmit');

  const dropZone = document.getElementById('dropZone');
  const photoInput = document.getElementById('photoInput');
  const dropZonePrompt = document.getElementById('dropZonePrompt');
  const photoPreviewWrap = document.getElementById('photoPreviewWrap');
  const photoPreview = document.getElementById('photoPreview');
  const btnRemovePhoto = document.getElementById('btnRemovePhoto');
  const photoSizeBadge = document.getElementById('photoSizeBadge');

  const btnOpenWebcam = document.getElementById('btnOpenWebcam');
  const webcamModal = document.getElementById('webcamModal');
  const btnCloseWebcam = document.getElementById('btnCloseWebcam');
  const btnCancelWebcam = document.getElementById('btnCancelWebcam');
  const btnSnapPhoto = document.getElementById('btnSnapPhoto');
  const webcamVideo = document.getElementById('webcamVideo');
  const captureCanvas = document.getElementById('captureCanvas');

  const studentTableBody = document.getElementById('studentTableBody');
  const studentCountBadge = document.getElementById('studentCountBadge');
  const btnRefreshList = document.getElementById('btnRefreshList');
  const searchInput = document.getElementById('searchInput');

  // Set default dates
  const today = new Date();
  const threeYearsLater = new Date();
  threeYearsLater.setFullYear(today.getFullYear() + 3);

  document.getElementById('beginTime').value = today.toISOString().split('T')[0];
  document.getElementById('endTime').value = threeYearsLater.toISOString().split('T')[0];

  // ----------------------------------------------------
  // Toast Notifications
  // ----------------------------------------------------
  function showToast(title, message, type = 'info') {
    const container = document.getElementById('toastContainer');
    const toast = document.createElement('div');

    const borderColors = {
      success: 'border-emerald-500/50 bg-emerald-950/80 text-emerald-200',
      error: 'border-rose-500/50 bg-rose-950/80 text-rose-200',
      warning: 'border-amber-500/50 bg-amber-950/80 text-amber-200',
      info: 'border-indigo-500/50 bg-indigo-950/80 text-indigo-200',
    };

    toast.className = `p-4 rounded-xl border shadow-xl backdrop-blur-md transition-all duration-300 transform translate-y-2 opacity-0 animate-fade-in ${
      borderColors[type] || borderColors.info
    }`;

    toast.innerHTML = `
      <div class="flex items-start gap-3">
        <div class="flex-1 text-xs">
          <div class="font-bold text-sm mb-0.5">${title}</div>
          <div class="text-slate-300 opacity-90">${message}</div>
        </div>
        <button class="text-slate-400 hover:text-white" onclick="this.parentElement.parentElement.remove()">
          ✕
        </button>
      </div>
    `;

    container.appendChild(toast);
    setTimeout(() => {
      toast.classList.remove('translate-y-2', 'opacity-0');
    }, 10);

    setTimeout(() => {
      toast.classList.add('opacity-0', 'translate-y-2');
      setTimeout(() => toast.remove(), 300);
    }, 5000);
  }

  // ----------------------------------------------------
  // Gateway Connection Check
  // ----------------------------------------------------
  async function checkGatewayStatus() {
    statusBadge.className = 'flex items-center gap-2 px-3 py-1.5 rounded-lg border text-xs font-medium bg-amber-500/10 border-amber-500/30 text-amber-300';
    statusText.textContent = 'Checking...';

    try {
      const res = await fetch('/api/status');
      const data = await res.json();

      if (data.connected) {
        statusBadge.className = 'flex items-center gap-2 px-3 py-1.5 rounded-lg border text-xs font-medium bg-emerald-500/10 border-emerald-500/30 text-emerald-300';
        statusText.textContent = 'Connected (Artemis 200)';
        diagnosticBanner.classList.add('hidden');
      } else {
        statusBadge.className = 'flex items-center gap-2 px-3 py-1.5 rounded-lg border text-xs font-medium bg-rose-500/10 border-rose-500/30 text-rose-300';
        const errCode = data.artemis_response?.code || '502';
        statusText.textContent = `Gateway Error (${errCode})`;
        diagnosticBanner.classList.remove('hidden');
      }

      if (data.target_org_name) {
        targetOrgLabel.textContent = data.target_org_name;
        orgFilterLabel.textContent = data.target_org_name;
      }
      if (data.target_org_code) {
        targetOrgCode.textContent = data.target_org_code;
        currentOrgCode = data.target_org_code;
      }
    } catch (err) {
      statusBadge.className = 'flex items-center gap-2 px-3 py-1.5 rounded-lg border text-xs font-medium bg-rose-500/10 border-rose-500/30 text-rose-300';
      statusText.textContent = 'Backend Offline';
      diagnosticBanner.classList.remove('hidden');
    }
  }

  btnCheckStatus.addEventListener('click', () => {
    checkGatewayStatus();
    loadStudents();
  });

  // ----------------------------------------------------
  // Image Compression & Processing (Max 200 KB JPEG)
  // ----------------------------------------------------
  function processAndCompressImage(file) {
    if (!file.type.match(/image\/(jpeg|png|webp)/)) {
      showToast('Invalid File', 'Please upload a JPEG or PNG image.', 'warning');
      return;
    }

    const reader = new FileReader();
    reader.onload = (e) => {
      const img = new Image();
      img.onload = () => {
        const canvas = document.createElement('canvas');
        let width = img.width;
        let height = img.height;

        // Resize if larger than 800px on any side
        const maxDim = 800;
        if (width > maxDim || height > maxDim) {
          if (width > height) {
            height = Math.round((height * maxDim) / width);
            width = maxDim;
          } else {
            width = Math.round((width * maxDim) / height);
            height = maxDim;
          }
        }

        canvas.width = width;
        canvas.height = height;
        const ctx = canvas.getContext('2d');
        ctx.drawImage(img, 0, 0, width, height);

        // Compress iteratively to ensure size < 200 KB
        let quality = 0.85;
        let base64 = canvas.toDataURL('image/jpeg', quality);
        let byteSize = Math.round((base64.length * 3) / 4);

        while (byteSize > 190 * 1024 && quality > 0.3) {
          quality -= 0.1;
          base64 = canvas.toDataURL('image/jpeg', quality);
          byteSize = Math.round((base64.length * 3) / 4);
        }

        setPhoto(base64, byteSize);
      };
      img.src = e.target.result;
    };
    reader.readAsDataURL(file);
  }

  function setPhoto(base64Data, byteSize) {
    currentPhotoBase64 = base64Data;
    photoPreview.src = base64Data;
    dropZonePrompt.classList.add('hidden');
    photoPreviewWrap.classList.remove('hidden');

    const kb = (byteSize / 1024).toFixed(1);
    photoSizeBadge.textContent = `${kb} KB / 200 KB`;
    photoSizeBadge.classList.remove('hidden');

    if (byteSize > 200 * 1024) {
      photoSizeBadge.className = 'text-[10px] font-mono px-1.5 py-0.5 rounded bg-rose-900 text-rose-300';
    } else {
      photoSizeBadge.className = 'text-[10px] font-mono px-1.5 py-0.5 rounded bg-emerald-900 text-emerald-300';
    }
    if (window.lucide) window.lucide.createIcons();
  }

  function clearPhoto() {
    currentPhotoBase64 = null;
    photoInput.value = '';
    photoPreview.src = '';
    photoPreviewWrap.classList.add('hidden');
    dropZonePrompt.classList.remove('hidden');
    photoSizeBadge.classList.add('hidden');
  }

  btnRemovePhoto.addEventListener('click', (e) => {
    e.stopPropagation();
    clearPhoto();
  });

  dropZone.addEventListener('click', () => photoInput.click());
  photoInput.addEventListener('change', (e) => {
    if (e.target.files && e.target.files[0]) {
      processAndCompressImage(e.target.files[0]);
    }
  });

  // Drag and drop
  dropZone.addEventListener('dragover', (e) => {
    e.preventDefault();
    dropZone.classList.add('border-indigo-500', 'bg-indigo-950/30');
  });
  dropZone.addEventListener('dragleave', () => {
    dropZone.classList.remove('border-indigo-500', 'bg-indigo-950/30');
  });
  dropZone.addEventListener('drop', (e) => {
    e.preventDefault();
    dropZone.classList.remove('border-indigo-500', 'bg-indigo-950/30');
    if (e.dataTransfer.files && e.dataTransfer.files[0]) {
      processAndCompressImage(e.dataTransfer.files[0]);
    }
  });

  // ----------------------------------------------------
  // Webcam Capture
  // ----------------------------------------------------
  btnOpenWebcam.addEventListener('click', async () => {
    try {
      webcamStream = await navigator.mediaDevices.getUserMedia({
        video: { width: { ideal: 640 }, height: { ideal: 480 }, facingMode: 'user' },
      });
      webcamVideo.srcObject = webcamStream;
      webcamModal.classList.remove('hidden');
    } catch (err) {
      showToast('Camera Error', 'Could not access webcam: ' + err.message, 'error');
    }
  });

  function stopWebcam() {
    if (webcamStream) {
      webcamStream.getTracks().forEach((track) => track.stop());
      webcamStream = null;
    }
    webcamModal.classList.add('hidden');
  }

  btnCloseWebcam.addEventListener('click', stopWebcam);
  btnCancelWebcam.addEventListener('click', stopWebcam);

  btnSnapPhoto.addEventListener('click', () => {
    if (!webcamVideo.videoWidth) return;
    captureCanvas.width = webcamVideo.videoWidth;
    captureCanvas.height = webcamVideo.videoHeight;
    const ctx = captureCanvas.getContext('2d');
    ctx.drawImage(webcamVideo, 0, 0, captureCanvas.width, captureCanvas.height);

    const base64 = captureCanvas.toDataURL('image/jpeg', 0.85);
    const byteSize = Math.round((base64.length * 3) / 4);
    setPhoto(base64, byteSize);
    stopWebcam();
  });

  // ----------------------------------------------------
  // Enroll Student Form Submit
  // ----------------------------------------------------
  enrollForm.addEventListener('submit', async (e) => {
    e.preventDefault();

    const personCode = document.getElementById('personCode').value.trim();
    const personGivenName = document.getElementById('personGivenName').value.trim();
    const personFamilyName = document.getElementById('personFamilyName').value.trim();
    const gender = document.getElementById('gender').value;
    const phoneNo = document.getElementById('phoneNo').value.trim();
    const email = document.getElementById('email').value.trim();
    const beginTime = document.getElementById('beginTime').value;
    const endTime = document.getElementById('endTime').value;

    if (!personCode || !personGivenName) {
      showToast('Validation Error', 'Student ID and First Name are required.', 'warning');
      return;
    }

    const gates = [...document.querySelectorAll('#gateList input[type=checkbox]:checked')].flatMap((cb) => cb.value.split(','));

    const payload = {
      personCode,
      personGivenName,
      personFamilyName,
      gender,
      phoneNo,
      email,
      beginTime,
      endTime,
      photo: currentPhotoBase64 || '',
      orgIndexCode: currentOrgCode || undefined,
      gates,
    };

    btnSubmit.disabled = true;
    btnSubmit.innerHTML = `
      <i data-lucide="loader-2" class="w-4 h-4 animate-spin"></i>
      <span>Enrolling into HikCentral...</span>
    `;
    if (window.lucide) window.lucide.createIcons();

    try {
      const res = await fetch('/students', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });

      const result = await res.json();

      if (res.ok && result.code === '0') {
        const sync = result.hikSync || {};
        if (sync.status === 'synced') {
          showToast('Success!', `Student ${personGivenName} (${personCode}) saved to cloud and synced to HikCentral. ${sync.msg || ''}`, 'success');
        } else {
          showToast('Saved to cloud, HikCentral sync incomplete', sync.msg || 'Unknown sync result.', 'warning');
        }
        enrollForm.reset();
        clearPhoto();
        document.getElementById('beginTime').value = today.toISOString().split('T')[0];
        document.getElementById('endTime').value = threeYearsLater.toISOString().split('T')[0];
        loadStudents();
      } else {
        const errorMsg = result.msg || `Gateway error code: ${result.code}`;
        showToast('Enrollment Failed', errorMsg, 'error');
        if (result.code === '502' || result.code === 'CONNECTION_ERROR') {
          diagnosticBanner.classList.remove('hidden');
        }
      }
    } catch (err) {
      showToast('Network Error', err.message, 'error');
    } finally {
      btnSubmit.disabled = false;
      btnSubmit.innerHTML = `
        <i data-lucide="user-plus" class="w-4 h-4"></i>
        <span>Add Student to HikCentral</span>
      `;
      if (window.lucide) window.lucide.createIcons();
    }
  });

  // ----------------------------------------------------
  // Load & Render Students List
  // ----------------------------------------------------
  async function loadStudents() {
    studentTableBody.innerHTML = `
      <tr>
        <td colspan="5" class="py-12 text-center text-slate-500">
          <i data-lucide="loader-2" class="w-6 h-6 animate-spin mx-auto mb-2 text-indigo-400"></i>
          Fetching students from Artemis...
        </td>
      </tr>
    `;
    if (window.lucide) window.lucide.createIcons();

    try {
      const res = await fetch('/students');
      const data = await res.json();

      if (res.ok && data.code === '0') {
        const list = data.data?.list || (Array.isArray(data.data) ? data.data : []);
        enrolledStudents = list;
        renderStudentTable(enrolledStudents);
      } else {
        studentTableBody.innerHTML = `
          <tr>
            <td colspan="5" class="py-8 text-center text-slate-400">
              <div class="text-amber-400 mb-1 font-semibold">Could not retrieve student list</div>
              <div class="text-xs text-slate-500">${data.msg || 'OpenAPI Gateway returned code ' + data.code}</div>
            </td>
          </tr>
        `;
        studentCountBadge.textContent = '0';
      }
    } catch (err) {
      studentTableBody.innerHTML = `
        <tr>
          <td colspan="5" class="py-8 text-center text-slate-400">
            <div class="text-rose-400 mb-1 font-semibold">Connection Error</div>
            <div class="text-xs text-slate-500">${err.message}</div>
          </td>
        </tr>
      `;
      studentCountBadge.textContent = '0';
    }
  }

  function renderStudentTable(students) {
    const query = searchInput.value.toLowerCase().trim();
    const filtered = students.filter((s) => {
      const name = `${s.personGivenName || ''} ${s.personFamilyName || ''} ${s.personName || ''}`.toLowerCase();
      const code = (s.personCode || s.certificateNo || '').toLowerCase();
      const phone = (s.phoneNo || '').toLowerCase();
      return name.includes(query) || code.includes(query) || phone.includes(query);
    });

    studentCountBadge.textContent = filtered.length;

    if (filtered.length === 0) {
      studentTableBody.innerHTML = `
        <tr>
          <td colspan="5" class="py-10 text-center text-slate-500">
            No students found in this organization.
          </td>
        </tr>
      `;
      return;
    }

    studentTableBody.innerHTML = filtered
      .map((s) => {
        const id = s.personId || s.id;
        const code = s.personCode || s.certificateNo || '—';
        const fullName = `${s.personGivenName || ''} ${s.personFamilyName || ''}`.trim() || s.personName || 'Unnamed';
        const genderLabel = s.gender === '1' || s.gender === 1 ? 'Male' : s.gender === '2' || s.gender === 2 ? 'Female' : '—';
        const phone = s.phoneNo || '—';
        const email = s.email || '—';
        const validUntil = s.endTime ? s.endTime.split('T')[0] : 'Permanent';
        const sync = s.hikSyncStatus;
        const syncBadge = !sync ? '' : sync === 'synced'
          ? `<span class="text-[10px] px-1.5 py-0.5 rounded bg-emerald-900 text-emerald-300">HikCentral synced</span>`
          : sync === 'partial'
            ? `<span class="text-[10px] px-1.5 py-0.5 rounded bg-amber-900 text-amber-300">HikCentral partial</span>`
            : `<span class="text-[10px] px-1.5 py-0.5 rounded bg-rose-900 text-rose-300">Not in HikCentral</span>`;
        const retryBtn = sync && sync !== 'synced'
          ? `<button onclick="handleResyncStudent('${id}', '${fullName}')"
               class="mr-1 px-2 py-1 rounded bg-amber-500/10 hover:bg-amber-500/20 text-amber-400 border border-amber-500/20 transition text-[11px] font-medium"
               title="Retry HikCentral sync">Retry sync</button>`
          : '';

        return `
          <tr class="hover:bg-slate-800/40 transition">
            <td class="py-3 px-3">
              <div class="flex items-center gap-2.5">
                <div class="w-8 h-8 rounded-full bg-slate-700 flex items-center justify-center text-indigo-300 font-bold text-xs uppercase">
                  ${fullName.charAt(0) || 'S'}
                </div>
                <div>
                  <div class="font-semibold text-slate-200">${fullName}</div>
                  <div class="text-[10px] text-slate-400">${genderLabel}</div>
                </div>
              </div>
            </td>
            <td class="py-3 px-3 font-mono text-slate-300">
              <div>${code}</div>
              ${syncBadge}
              ${(s.gates || []).length
                ? `<div class="text-[10px] text-slate-400 mt-0.5">Gates: ${s.gates.map((g) => g.split('_')[0].split('.').pop()).join(' · ')}</div>`
                : ''}
            </td>
            <td class="py-3 px-3">
              <div class="text-slate-300">${phone}</div>
              <div class="text-[10px] text-slate-500">${email}</div>
            </td>
            <td class="py-3 px-3 text-slate-400">${validUntil}</td>
            <td class="py-3 px-3 text-right">
              ${retryBtn}
              <button onclick="handleDeleteStudent('${id}', '${fullName}')"
                class="px-2 py-1 rounded bg-rose-500/10 hover:bg-rose-500/20 text-rose-400 border border-rose-500/20 transition text-[11px] font-medium"
                title="Delete Student">
                Delete
              </button>
            </td>
          </tr>
        `;
      })
      .join('');

    if (window.lucide) window.lucide.createIcons();
  }

  // Search filter
  searchInput.addEventListener('input', () => renderStudentTable(enrolledStudents));
  btnRefreshList.addEventListener('click', loadStudents);

  // Delete student handler attached to window
  window.handleDeleteStudent = async (personId, name) => {
    if (!confirm(`Are you sure you want to delete student "${name}" from HikCentral?`)) {
      return;
    }

    try {
      const res = await fetch(`/students/${personId}`, { method: 'DELETE' });
      const data = await res.json();

      if (res.ok && data.code === '0') {
        showToast('Deleted', `Student "${name}" has been removed.`, 'success');
        loadStudents();
      } else {
        showToast('Delete Failed', data.msg || `Error code: ${data.code}`, 'error');
      }
    } catch (err) {
      showToast('Network Error', err.message, 'error');
    }
  };

  // Retry HikCentral sync for a student already in the cloud
  window.handleResyncStudent = async (studentId, name) => {
    try {
      const res = await fetch(`/students/${encodeURIComponent(studentId)}/sync`, { method: 'POST' });
      const data = await res.json();
      const status = data.hikSync?.status;
      if (status === 'synced') {
        showToast('Synced', `Student "${name}": ${data.msg}`, 'success');
      } else {
        showToast(status === 'partial' ? 'Partially synced' : 'Sync failed', data.msg || `Error code: ${data.code}`, status === 'partial' ? 'warning' : 'error');
      }
      loadStudents();
    } catch (err) {
      showToast('Network Error', err.message, 'error');
    }
  };

  // ----------------------------------------------------
  // Load Gates (door devices) for the registration form
  // ----------------------------------------------------
  async function loadGates() {
    const wrap = document.getElementById('gateList');
    if (!wrap) return;

    try {
      const res = await fetch('/api/gates');
      const data = await res.json();
      if (!res.ok || data.code !== '0') {
        wrap.innerHTML = `<div class="text-[11px] text-rose-400">Could not load gates: ${data.msg || res.status}</div>`;
        return;
      }
      if (data.gates.length === 0) {
        wrap.innerHTML = `<div class="text-[11px] text-slate-500">No gates found in HikCentral access levels.</div>`;
        return;
      }
      // Pair gates by name: "GCEM-Entry" / "GCEM-Exit" (and devices sharing an access level) become one gate
      const roleRe = /[\s_-]*(entry|exit|in|out)$/i;
      const baseName = (n) => String(n || '').trim().replace(roleRe, '') || String(n || '');
      const roleOf = (g) => {
        const m = `${g.accessLevelName} ${g.area}`.match(/\b(entry|exit)\b/i);
        return m ? m[1][0].toUpperCase() + m[1].slice(1).toLowerCase() : '';
      };
      const groups = new Map();
      const keyByLevel = new Map();
      data.gates.forEach((g) => {
        const key = keyByLevel.get(g.accessLevelId) || baseName(g.accessLevelName).toLowerCase() || g.accessLevelId;
        keyByLevel.set(g.accessLevelId, key);
        if (!groups.has(key)) groups.set(key, { name: baseName(g.accessLevelName) || g.device, gates: [] });
        groups.get(key).gates.push(g);
      });

      const dot = (online) => online === true ? 'text-emerald-400' : online === false ? 'text-rose-400' : 'text-slate-500';
      wrap.innerHTML = [...groups.values()].sort((a, b) => a.name.localeCompare(b.name)).map((grp) => {
        const devices = grp.gates
          .sort((a, b) => a.device.localeCompare(b.device, undefined, { numeric: true }))
          .map((g) => {
            const role = roleOf(g);
            return `<span class="inline-flex items-center gap-1 text-[10px] text-slate-300 font-mono" title="${esc(g.device)}${g.area ? ' · ' + esc(g.area) : ''}">
                <span class="${dot(g.online)}">●</span>${esc(g.device)}${role ? `<span class="text-slate-500 font-sans">(${role})</span>` : ''}
              </span>`;
          }).join('<span class="text-slate-600 text-[10px]">⇄</span>');
        const allOnline = grp.gates.every((g) => g.online === true);
        const anyOffline = grp.gates.some((g) => g.online === false);
        const status = allOnline
          ? '<span class="text-[10px] text-emerald-400">● online</span>'
          : anyOffline
            ? `<span class="text-[10px] text-rose-400">● ${grp.gates.length > 1 && grp.gates.some((g) => g.online) ? 'partly offline' : 'offline'}</span>`
            : '<span class="text-[10px] text-slate-500">● unknown</span>';
        const pairTag = grp.gates.length > 1
          ? `<span class="text-[10px] text-amber-300">${grp.gates.length} devices linked</span>`
          : '';
        return `
          <label class="flex items-center justify-between gap-2 px-2.5 py-1.5 rounded-lg bg-slate-800/70 border border-slate-700 cursor-pointer hover:border-indigo-500/60">
            <span class="flex items-start gap-2">
              <input type="checkbox" value="${esc(grp.gates.map((g) => g.gateId).join(','))}"
                class="gate-check mt-0.5 w-4 h-4 rounded text-indigo-600 focus:ring-indigo-500 bg-slate-800 border-slate-600">
              <span class="flex flex-col gap-0.5">
                <span class="text-xs text-white font-semibold">${esc(grp.name)}</span>
                <span class="flex flex-wrap items-center gap-1.5">${devices}</span>
              </span>
            </span>
            <span class="flex items-center gap-2 shrink-0">${pairTag}${status}</span>
          </label>`;
      }).join('');
    } catch (err) {
      wrap.innerHTML = `<div class="text-[11px] text-rose-400">Could not load gates: ${err.message}</div>`;
    }
  }

  // ----------------------------------------------------
  // Access Logs (test students only)
  // ----------------------------------------------------
  const logTableBody = document.getElementById('logTableBody');
  const logCountBadge = document.getElementById('logCountBadge');
  const logStudentFilter = document.getElementById('logStudentFilter');
  const logDaysFilter = document.getElementById('logDaysFilter');
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

  async function loadLogs() {
    if (!logTableBody) return;
    logTableBody.innerHTML = '<tr><td colspan="4" class="py-8 text-center text-slate-500">Loading access logs...</td></tr>';
    const params = new URLSearchParams({ days: logDaysFilter.value });
    if (logStudentFilter.value) params.set('studentId', logStudentFilter.value);

    try {
      const res = await fetch(`/api/logs?${params}`);
      const data = await res.json();
      if (!res.ok) throw new Error(data.msg || `HTTP ${res.status}`);

      // Keep the student dropdown in sync (only when showing everyone, so the list is complete)
      if (!logStudentFilter.value) {
        logStudentFilter.innerHTML = '<option value="">All test students</option>' +
          data.students.map((s) => `<option value="${esc(s.studentId)}">${esc(s.name)} (${esc(s.studentId)})</option>`).join('');
      }

      logCountBadge.textContent = data.total;
      if (data.code === 'PARTIAL') showToast('Some logs missing', data.msg, 'warning');

      if (data.logs.length === 0) {
        const who = data.students.length ? 'these test students' : 'any test student (none found in HikCentral)';
        logTableBody.innerHTML = `<tr><td colspan="4" class="py-8 text-center text-slate-500">No access events for ${who} in this period.</td></tr>`;
        return;
      }
      logTableBody.innerHTML = data.logs.map((l) => {
        const t = l.time ? new Date(l.time).toLocaleString() : '-';
        const ok = l.eventType === 196893;
        return `
          <tr class="hover:bg-slate-700/20">
            <td class="py-2 px-3 font-mono text-slate-300 whitespace-nowrap">${esc(t)}</td>
            <td class="py-2 px-3"><div class="text-white">${esc(l.name)}</div><div class="text-[10px] text-slate-500 font-mono">${esc(l.studentId)}</div></td>
            <td class="py-2 px-3 font-mono text-slate-300">${esc(l.device || l.door)}</td>
            <td class="py-2 px-3 ${ok ? 'text-emerald-400' : 'text-amber-300'}">${esc(l.event)}</td>
          </tr>`;
      }).join('');
    } catch (err) {
      logCountBadge.textContent = '0';
      logTableBody.innerHTML = `<tr><td colspan="4" class="py-8 text-center text-rose-400">Could not load logs: ${esc(err.message)}</td></tr>`;
    }
  }

  document.getElementById('btnRefreshLogs')?.addEventListener('click', loadLogs);
  logStudentFilter?.addEventListener('change', loadLogs);
  logDaysFilter?.addEventListener('change', loadLogs);

  // Initial load
  checkGatewayStatus();
  loadStudents();
  loadGates();
  loadLogs();
});
