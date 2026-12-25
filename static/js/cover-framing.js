// Reposition a cover banner: drag the picture (or use the arrow keys) to
// choose which part stays in view, zoom with the slider, then Save.
//
// The banner ([data-cover]) holds an img.cover-img whose CSS uses
// --cover-x / --cover-y (the point of the picture kept in view, in %) and
// --cover-zoom. Those three numbers are what's saved, so the framing holds
// at every banner size.
(function () {
  'use strict';

  var KEY_STEP = 12; // px per arrow key press (Shift: ×4)

  function clamp(value, low, high) {
    return Math.min(high, Math.max(low, value));
  }

  function round(value, places) {
    var f = Math.pow(10, places);
    return Math.round(value * f) / f;
  }

  function setup(banner) {
    var img = banner.querySelector('.cover-img');
    var start = banner.querySelector('[data-cover-edit]');
    var bar = banner.querySelector('.cover-frame-bar');
    var hint = banner.querySelector('.cover-frame-hint');
    if (!img || !start || !bar) return;

    var zoomInput = bar.querySelector('[data-cover-zoom]');
    var status = bar.querySelector('.cover-frame-status');
    var saveButton = bar.querySelector('[data-cover-save]');
    var csrf = bar.querySelector('input[name="csrf_token"]').value;
    var zoomMin = Number(zoomInput.min);
    var zoomMax = Number(zoomInput.max);

    var saved = { x: Number(img.dataset.x), y: Number(img.dataset.y), zoom: Number(img.dataset.zoom) };
    var defaults = {
      x: Number(img.dataset.defaultX),
      y: Number(img.dataset.defaultY),
      zoom: Number(img.dataset.defaultZoom)
    };
    var state = { x: saved.x, y: saved.y, zoom: saved.zoom };
    var drag = null;
    var framing = false;

    function apply() {
      img.style.setProperty('--cover-x', state.x + '%');
      img.style.setProperty('--cover-y', state.y + '%');
      img.style.setProperty('--cover-zoom', state.zoom);
      zoomInput.value = state.zoom;
    }

    // How far the scaled picture overhangs the banner, in px. Moving the
    // pointer by that much takes the kept point from 0 % to 100 %.
    function overhang() {
      var box = banner.getBoundingClientRect();
      if (!img.naturalWidth || !img.naturalHeight) return { x: 0, y: 0 };
      var scale = Math.max(box.width / img.naturalWidth, box.height / img.naturalHeight) * state.zoom;
      return { x: img.naturalWidth * scale - box.width, y: img.naturalHeight * scale - box.height };
    }

    function move(dx, dy) {
      var room = overhang();
      if (room.x > 0.5) state.x = round(clamp(state.x - (dx / room.x) * 100, 0, 100), 2);
      if (room.y > 0.5) state.y = round(clamp(state.y - (dy / room.y) * 100, 0, 100), 2);
      apply();
    }

    function setStatus(text) {
      status.textContent = text || '';
    }

    function open() {
      framing = true;
      banner.classList.add('is-framing');
      bar.hidden = false;
      if (hint) hint.hidden = false;
      setStatus('');
      // Focus on the banner: arrow keys move the picture straight away
      banner.focus({ preventScroll: true });
    }

    function close() {
      framing = false;
      drag = null;
      banner.classList.remove('is-framing', 'is-dragging');
      bar.hidden = true;
      if (hint) hint.hidden = true;
      start.focus();
    }

    function cancel() {
      state = { x: saved.x, y: saved.y, zoom: saved.zoom };
      apply();
      close();
    }

    async function save() {
      saveButton.disabled = true;
      setStatus('Saving…');
      var body = new FormData();
      body.append('x', state.x);
      body.append('y', state.y);
      body.append('zoom', state.zoom);
      try {
        var response = await fetch(bar.dataset.saveUrl, {
          method: 'POST',
          body: body,
          credentials: 'same-origin',
          headers: { 'X-Requested-With': 'fetch', 'X-CSRFToken': csrf, Accept: 'application/json' }
        });
        if (response.status === 401) {
          window.location.href = (await response.json()).login_url;
          return;
        }
        if (!response.ok) throw new Error('HTTP ' + response.status);
        var result = await response.json();
        saved = { x: result.x, y: result.y, zoom: result.zoom };
        state = { x: saved.x, y: saved.y, zoom: saved.zoom };
        apply();
        close();
      } catch (error) {
        setStatus("Couldn't save. Try again.");
      } finally {
        saveButton.disabled = false;
      }
    }

    // Dragging anywhere on the banner except its buttons
    banner.addEventListener('pointerdown', function (event) {
      if (!framing || event.button !== 0) return;
      if (event.target.closest('.cover-frame-bar, .ap-cover-tools, .pf-cover-tools, a, button, label, input')) return;
      event.preventDefault();
      drag = { x: event.clientX, y: event.clientY, id: event.pointerId };
      banner.setPointerCapture(event.pointerId);
      banner.classList.add('is-dragging');
    });
    banner.addEventListener('pointermove', function (event) {
      if (!drag || event.pointerId !== drag.id) return;
      move(event.clientX - drag.x, event.clientY - drag.y);
      drag.x = event.clientX;
      drag.y = event.clientY;
    });
    function endDrag(event) {
      if (!drag || event.pointerId !== drag.id) return;
      drag = null;
      banner.classList.remove('is-dragging');
    }
    banner.addEventListener('pointerup', endDrag);
    banner.addEventListener('pointercancel', endDrag);

    banner.addEventListener('keydown', function (event) {
      if (!framing) return;
      if (event.key === 'Escape') {
        event.preventDefault();
        cancel();
        return;
      }
      // Arrow keys move the picture, except on the zoom slider (which uses them)
      if (event.target === zoomInput) return;
      var step = event.shiftKey ? KEY_STEP * 4 : KEY_STEP;
      var moves = { ArrowLeft: [step, 0], ArrowRight: [-step, 0], ArrowUp: [0, step], ArrowDown: [0, -step] };
      var delta = moves[event.key];
      if (!delta) return;
      event.preventDefault();
      move(delta[0], delta[1]);
    });

    zoomInput.addEventListener('input', function () {
      state.zoom = round(clamp(Number(zoomInput.value), zoomMin, zoomMax), 3);
      apply();
    });
    bar.querySelector('[data-cover-reset]').addEventListener('click', function () {
      state = { x: defaults.x, y: defaults.y, zoom: defaults.zoom };
      apply();
    });
    bar.querySelector('[data-cover-cancel]').addEventListener('click', cancel);
    saveButton.addEventListener('click', save);
    start.addEventListener('click', open);

    apply();
    start.hidden = false; // only offered with JavaScript
  }

  document.querySelectorAll('[data-cover]').forEach(setup);
})();
