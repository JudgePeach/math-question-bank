#include <mupdf/fitz.h>
#include <stdio.h>

/* Keep MuPDF's setjmp/longjmp frames on the C side of the boundary. */
static void inspect_page(fz_context *ctx, fz_document *doc, int number) {
    fz_page *page = NULL;
    fz_buffer *text = NULL;
    fz_pixmap *image = NULL;
    FILE *out = NULL;
    unsigned char *bytes;
    char name[64];
    fz_var(page);
    fz_var(image);
    fz_var(text);
    fz_var(out);
    fz_try(ctx) {
        page = fz_load_page(ctx, doc, number);
        fz_rect bounds = fz_bound_page(ctx, page);
        if (!(bounds.x1 > bounds.x0 && bounds.y1 > bounds.y0 &&
              bounds.x1-bounds.x0 <= 4096 && bounds.y1-bounds.y0 <= 4096))
            fz_throw(ctx, FZ_ERROR_LIMIT, "page size");
        const fz_matrix identity = {1, 0, 0, 1, 0, 0};
        image = fz_new_pixmap_from_page(ctx, page, identity, fz_device_rgb(ctx), 0);
        text = fz_new_buffer_from_page(ctx, page, NULL);
        size_t length = fz_buffer_storage(ctx, text, &bytes);
        snprintf(name, sizeof(name), "page-%d.bin", number);
        out = fopen(name, "wb");
        if (!out || fprintf(out, "%d %d %zu\n", image->w, image->h, length) < 0 ||
            (length && fwrite(bytes, 1, length, out) != length))
            fz_throw(ctx, FZ_ERROR_SYSTEM, "write text");
        for (int i = 0; i < image->h; ++i) {
            size_t width = 3 * (size_t)image->w;
            if (image->n != 3 ||
                fwrite(image->samples + i * image->stride, 1, width, out) != width)
                fz_throw(ctx, FZ_ERROR_SYSTEM, "write samples");
        }
        if (fflush(out) != 0)
            fz_throw(ctx, FZ_ERROR_SYSTEM, "flush");
    }
    fz_always(ctx) {
        if (out) fclose(out);
        fz_drop_buffer(ctx, text);
        fz_drop_pixmap(ctx, image);
        fz_drop_page(ctx, page);
    }
    fz_catch(ctx) {
        fz_rethrow(ctx);
    }
}

int inspect_fixture(void) {
    fz_context *ctx = fz_new_context(NULL, NULL, FZ_STORE_DEFAULT);
    fz_document *doc = NULL;
    int pages = -1;
    if (!ctx) return -1;
    fz_var(doc);
    fz_var(pages);
    fz_try(ctx) {
        fz_register_document_handlers(ctx);
        doc = fz_open_document(ctx, "fixture.pdf");
        pages = fz_count_pages(ctx, doc);
        if (pages < 1 || pages > 10)
            fz_throw(ctx, FZ_ERROR_LIMIT, "page count");
        for (int i = 0; i < pages; ++i)
            inspect_page(ctx, doc, i);
    }
    fz_always(ctx) {
        fz_drop_document(ctx, doc);
    }
    fz_catch(ctx) {
        fz_report_error(ctx);
        pages = -1;
    }
    fz_drop_context(ctx);
    return pages;
}
