// Read visible evidence and links from main content before page navigation.
(() => {
    const root = document.querySelector('#mw-content-text') || document.querySelector('main') || document.body;
    return JSON.stringify({url: location.href, title: document.title,
        text: root ? root.innerText : '',
        links: root ? Array.from(root.querySelectorAll('a[href]'), a => a.href) : []});
})()
