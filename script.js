/* Local-only, dependency-free interactions. */
(() => {
  const tabs = [...document.querySelectorAll('[role="tab"]')];
  function activateTab(tab) {
    tabs.forEach((item) => {
      const selected = item === tab;
      item.setAttribute('aria-selected', String(selected));
      item.tabIndex = selected ? 0 : -1;
      document.getElementById(item.getAttribute('aria-controls')).hidden = !selected;
    });
  }
  tabs.forEach((tab, index) => {
    tab.addEventListener('click', () => activateTab(tab));
    tab.addEventListener('keydown', (event) => {
      let next;
      if (event.key === 'ArrowRight') next = (index + 1) % tabs.length;
      if (event.key === 'ArrowLeft') next = (index + tabs.length - 1) % tabs.length;
      if (event.key === 'Home') next = 0;
      if (event.key === 'End') next = tabs.length - 1;
      if (next !== undefined) {
        event.preventDefault();
        activateTab(tabs[next]);
        tabs[next].focus();
      }
    });
  });

  const dialog = document.querySelector('.image-dialog');
  const dialogImage = document.getElementById('dialog-image');
  document.querySelectorAll('.image-expand').forEach((button) => {
    button.addEventListener('click', () => {
      dialogImage.src = button.dataset.image;
      dialogImage.alt = button.dataset.alt;
      document.getElementById('dialog-caption').textContent = button.dataset.alt;
      dialog.showModal();
    });
  });
  document.querySelector('.dialog-close').addEventListener('click', () => dialog.close());
  dialog.addEventListener('click', (event) => {
    const bounds = dialog.getBoundingClientRect();
    if (event.target === dialog && (event.clientX < bounds.left || event.clientX > bounds.right || event.clientY < bounds.top || event.clientY > bounds.bottom)) dialog.close();
  });

  const videos = [...document.querySelectorAll('video')];
  videos.forEach((video) => {
    video.muted = true;
    // Start offscreen videos too; native controls remain available if playback is blocked.
    video.play().catch(() => {});
    video.addEventListener('error', () => {
      if (video.parentElement.querySelector('.video-error')) return;
      const message = document.createElement('p');
      message.className = 'video-error source-note';
      message.append('This video could not be played. ');
      const link = document.createElement('a');
      link.href = video.querySelector('source').getAttribute('src');
      link.textContent = 'Open the video file';
      message.append(link);
      video.insertAdjacentElement('afterend', message);
    });
  });

  const navLinks = [...document.querySelectorAll('.chapter-inner > a')];
  const sections = navLinks.map((link) => document.querySelector(link.getAttribute('href')));
  let scrollPending = false;
  function updateSection() {
    scrollPending = false;
    let active = 0;
    sections.forEach((section, index) => {
      if (section.getBoundingClientRect().top <= window.innerHeight * 0.38) active = index;
    });
    navLinks.forEach((link, index) => {
      link.classList.toggle('active', index === active);
      if (index === active) link.setAttribute('aria-current', 'location');
      else link.removeAttribute('aria-current');
    });
  }
  window.addEventListener('scroll', () => {
    if (!scrollPending) { scrollPending = true; requestAnimationFrame(updateSection); }
  }, { passive: true });
  updateSection();
  // Demo videos default to 4x; each card has a 1x / 2x / 4x / 8x switch.
  document.querySelectorAll('.demo-player').forEach((card) => {
    const video = card.querySelector('video');
    const buttons = [...card.querySelectorAll('.speed-group button')];
    let rate = 4;
    const apply = () => { video.defaultPlaybackRate = rate; video.playbackRate = rate; };
    apply();
    ['loadedmetadata', 'play'].forEach((type) => video.addEventListener(type, apply));
    buttons.forEach((b) => b.addEventListener('click', () => {
      rate = Number(b.dataset.rate);
      buttons.forEach((x) => x.setAttribute('aria-pressed', String(x === b)));
      apply();
    }));
  });
})();
