package com.jimi.updatenative;

import androidx.core.content.FileProvider;

/**
 * Separate manifest identity for ordinary chat attachments.
 *
 * Android merges providers by class name. Reusing FileProvider directly would
 * merge this narrow cache-only provider with the Flutter host's general provider
 * and conflict on both its authority and path metadata. A distinct subclass
 * keeps the existing attachment URI and directory whitelist independent.
 */
public final class ChatAttachmentProvider extends FileProvider {
    public ChatAttachmentProvider() {
        super(R.xml.chat_attachment_paths);
    }
}
