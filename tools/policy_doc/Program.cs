using System;
using System.IO;
using b2xtranslator.DocFileFormat;
using b2xtranslator.OpenXmlLib.WordprocessingML;
using b2xtranslator.StructuredStorage.Reader;
using b2xtranslator.WordprocessingMLMapping;

// A batch-only entrypoint. Paths are staging paths chosen by the Python importer.
// There is no UI, auto-open, network resolver, registry registration or macro host.
internal static class LegacyPolicyConverter
{
    internal static int Main(string[] args)
    {
        if (args.Length != 2 || !File.Exists(args[0]) || File.Exists(args[1]))
            return 2;
        try
        {
            using (var reader = new StructuredStorageReader(args[0]))
            {
                var doc = new WordDocument(reader);
                var type = Converter.DetectOutputType(doc);
                if (!String.Equals(Converter.GetConformFilename(args[1], type), args[1],
                                   StringComparison.OrdinalIgnoreCase))
                    return 3;
                var output = WordprocessingDocument.Create(args[1], type);
                Converter.Convert(doc, output);
            }
            return 0;
        }
        catch (Exception error)
        {
            // Filenames and document text never go to server logs.
#if DIAGNOSTIC
            Console.Error.WriteLine(error.GetType().Name);
            Console.Error.WriteLine(error.StackTrace);
#endif
            return 4;
        }
    }
}
