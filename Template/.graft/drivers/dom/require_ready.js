if (busy) return {ready: false, reason: 'a reply is still generating'};
if (!editor) return {ready: false, reason: candidates.length ?
    'the composer input is hidden' : 'no composer input was found'};
