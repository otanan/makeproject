import {libraryRequest} from './bridge';
import type {BinaryAsset} from './types';

/** Upload immutable binary bytes in bounded pieces, outside the editor snapshot. */
export async function uploadAsset(file: File, expectedLocation: string): Promise<BinaryAsset> {
    const {uploadId} = await libraryRequest<{uploadId: string}>({action: 'asset_upload_start', size: file.size, expectedLocation});
    try {
        for (let offset = 0; offset < file.size; offset += 512 * 1024) {
            const bytes = new Uint8Array(await file.slice(offset, offset + 512 * 1024).arrayBuffer());
            let binary = '';
            for (let index = 0; index < bytes.length; index += 8192) binary += String.fromCharCode(...bytes.subarray(index, index + 8192));
            await libraryRequest({action: 'asset_upload_chunk', uploadId, offset, data: btoa(binary), expectedLocation});
        }
        return await libraryRequest<BinaryAsset>({action: 'asset_upload_finish', uploadId, expectedLocation});
    } catch (reason) {
        await libraryRequest({action: 'asset_upload_cancel', uploadId, expectedLocation}).catch(() => {});
        throw reason;
    }
}
