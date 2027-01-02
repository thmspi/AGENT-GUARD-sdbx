// Read visible evidence and links from main content before page navigation.
(() => {
    const root = document.querySelector('#mw-content-text') || document.querySelector('main') || document.body;
    const anchors = root ? Array.from(root.querySelectorAll('a[href]')) : [];
    // Canonical link titles distinguish an article's name from its image caption or short label.
    const titles = anchors.filter(a => a.innerText.trim() && a.title && a.title !== a.innerText.trim())
        .slice(0, 20).map(a => `${a.innerText.trim()} [${a.title}]`);
    return JSON.stringify({url: location.href, title: document.title,
        text: root ? [...titles, root.innerText].join('\n') : '',
        links: anchors.map(a => a.href)});
})()
